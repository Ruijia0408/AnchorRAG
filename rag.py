"""Hybrid local retrieval (BGE-M3 + BM25Plus + BGE-reranker), sync, and MCP entrypoint."""
from __future__ import annotations

import index_state
import io
import json
import sqlite3
import sys
from pathlib import Path

from dbcore import index_lock, BACKGROUND, DB_PATH, ROOT, MODELS, connect, open_db, table_exists

root = ROOT
# Preserve the CLI, benchmark and Python entry points without owning model state.
from retrieval_runtime import (
    np, ort, model, encode, rank_batch, vector, terms, managed as _managed,
    query_vector as _query_vector, score as _score, batch_scores as _batch_scores,
    cached_corpus as _cached_corpus, _IDX_CACHE, _release_idle,
)

import library3 as lib
import retrieval_service
import retrieval_evidence
from retrieval_ranking import Scorer
import source
from pages3 import compact, docs, extract, files, index_document, key, length, packed, sha


def _stage(gate, label):
    if getattr(gate, 'progress', None):
        gate.phase = label
        gate.progress.stage(label)


def media_pipeline(db, gate, speech):
    import video3

    # Both GPU stages release their workers before the next starts. Only the final
    # association depends on aligned words. Don't block frame OCR on that CPU work.
    _stage(gate, '音视频转写')
    warnings, window = speech.transcribe_batch(db, gate)
    videos = db.execute("select 1 from media_slot where kind='视频' limit 1").fetchone()
    if videos:
        _stage(gate, '筛选关键帧')
        warnings += video3.frames_batch(db, gate)
    _stage(gate, '校准语音时间')
    warnings += speech.align_batch(db, gate, window)
    del window
    if videos:
        _stage(gate, '关联视频画面与语音')
        warnings += video3.associate(db, gate)
    return warnings


@_managed
@source.fingerprint_session()
def sync(db: sqlite3.Connection, gate=None, vision: bool = False, retry: bool = False, *, folder=None) -> list[str]:
    """Synchronize Documents/ into SQLite with exclusive file lock."""
    BACKGROUND.mkdir(exist_ok=True)
    with index_lock(BACKGROUND, wait=vision and not gate, message='已有索引任务正在执行，请稍后重试'):
        import catalog
        import rounds
        import structure

        catalog.schema(db)
        import documents
        documents.recover_moves(db)
        if folder is not None and not vision and gate is None:
            folder = folder.resolve()
            if not folder.is_relative_to(docs.resolve()):
                raise ValueError('超出资料库')
            if folder != docs.resolve() and folder.exists():
                structure.schema(db)
                plan = index_state.scoped_updates(db, folder, files(folder), key)
                if plan is not None:
                    changed, warnings = plan
                    # No partial inventory is ever used to infer removals or prune shared evidence.
                    return warnings + _index_documents(db, None, changed, scoped=True)
        if vision:
            _stage(gate, '归档投递箱')
            catalog.process(db, gate)
        _stage(gate, '扫描资料目录')
        snapshot = source.inventory()
        _stage(gate, '检查音视频')
        catalog.media_v1.refresh(db, gate, verify_legacy=vision, media=snapshot[1])
        warnings: list[str] = []
        if vision:
            import speech
            warnings += media_pipeline(db, gate, speech)
        _stage(gate, '建立文档索引')
        warnings += _sync(db, gate, snapshot)
        if vision:
            if gate and hasattr(gate, 'vision'):
                gate.vision = True
            _stage(gate, '提取视觉结构')
            warnings += structure.run(db, gate, vector, retry)
            _stage(gate, '更新资料分类')
            catalog.update(db, gate)
            _stage(gate, '独立复查')
            rounds.run(db, gate, retry)
        return warnings


def _flush_vectors(db, pending, check):
    """Batch SQL, never combine model inputs. Quantization depends on batch composition."""
    if not pending:
        return
    slots = ','.join('?' for _ in pending)
    known = {row[0] for row in db.execute(f'select id from vec where id in ({slots})', tuple(pending))}
    encoded = []

    def commit():
        if encoded:
            with db:
                db.executemany('insert or ignore into vec values(?,?,?)', encoded)

    try:
        for position, (idx, (chunk, page)) in enumerate(pending.items(), 1):
            if idx not in known:
                check(page, position, len(pending))
                encoded.append((idx, chunk, vector(chunk).tobytes()))
    finally:
        # Preserve completed work on cancellation, without publishing a partial file.
        commit()
    pending.clear()


def _sync(db: sqlite3.Connection, gate, snapshot=None) -> list[str]:
    import structure

    structure.schema(db)
    warnings: list[str] = []
    sources, media = source.inventory() if snapshot is None else snapshot
    import catalog
    catalog.reconcile(db, sources, media=media)
    warnings.extend(_index_documents(db, gate, sources))
    _stage(gate, '清理失效索引')
    _prune_index(db)
    return warnings


def _index_documents(db, gate, sources, *, scoped=False):
    import structure
    warnings = []

    total_sources = len(sources)
    progress = getattr(gate, 'progress', None)
    for ordinal, path in enumerate(sources, 1):
        h = None
        name = str(path)
        if progress:
            progress.pages, progress.step = 0, '校验文件'
        if gate:
            gate(path, ordinal, total_sources, 0)
        try:
            h = key(path)
            old = db.execute('select h,warn from stamp where path=?', (name,)).fetchone()
            if old and old[0] == h and db.execute(
                'select 1 from source_page where path=? and h=?', (name, h)
            ).fetchone():
                if old[1]:
                    warnings.append(old[1])
                continue
            if progress:
                progress.step = '打开文档'
            if gate:
                gate(path, ordinal, total_sources, 1)

            rows = []
            empty = []
            pages = []
            pending = {}

            def check(page, position, size):
                if gate:
                    if progress:
                        progress.step = f'向量化第 {page} 页 · 本组第 {position}/{size} 段'
                        page = len(pages)
                    gate(path, ordinal, total_sources, page)

            with index_document(path) as document:
                page_count = len(document) if document is not None else length(path)
                if progress:
                    progress.pages = page_count
                for page_no in range(1, page_count + 1):
                    if progress:
                        progress.step = '提取页面'
                    if gate:
                        gate(path, ordinal, total_sources, page_no)
                    obj = extract(path, page_no, document=document, index_db=db)
                    if obj['error']:
                        raise RuntimeError(obj['error'])
                    pages.append((page_no, obj))
                    body = obj['text'].strip()
                    if not body and not obj['visual']:
                        empty.append(page_no)
                    for start in range(0, len(body), 420):
                        chunk = body[start:start + 500]
                        idx = sha(chunk.encode())
                        pending.setdefault(idx, (chunk, page_no))
                        rows.append((name, h, page_no, 1 + start // 420, idx, obj['uid']))
                        if start + 500 >= len(body):
                            break
                    if len(pending) >= 16:
                        _flush_vectors(db, pending, check)
                _flush_vectors(db, pending, check)

            if progress:
                progress.step = '复核原件并写入索引'
                progress(gate.phase, path, ordinal, total_sources, page_count)
            if key(path) != h:
                raise ValueError('索引期间原件变化，请重试')
            warn = f'{name} 无可检索文字，建议回查原图 {empty[:15]}' if empty else ''
            if warn:
                warnings.append(warn)
            with db, structure.retire_replaced(db, name, scoped):
                db.execute('delete from origin where path=?', (name,))
                db.execute('delete from source_page where path=?', (name,))
                for page_no, obj in pages:
                    structure.remember(db, path, h, page_no, obj)
                db.executemany('insert into origin values(?,?,?,?,?,?)', rows)
                db.execute('insert or replace into stamp values(?,?,?)', (name, h, warn))
        except InterruptedError:
            raise
        except Exception as exc:
            warnings.append(f'{name} {str(exc)[:240]}')
            if h is not None:
                with db, structure.retire_replaced(db, name, scoped):
                    db.execute('delete from origin where path=? and h<>?', (name, h))
                    db.execute('delete from stamp where path=? and h<>?', (name, h))
                    db.execute('delete from source_page where path=? and h<>?', (name, h))
    return warnings


def _prune_index(db):
    import structure
    with db:
        db.execute(
            'delete from source_page where not exists'
            '(select 1 from stamp where stamp.path=source_page.path and stamp.h=source_page.h)'
        )
        has_unit = table_exists(db, 'unit')
        for table in ('node', 'branch', 'outline', 'evidence'):
            sql = f'delete from {table} where not exists(select 1 from source_page where source_page.uid={table}.uid)'
            if has_unit:
                sql += f' and not exists(select 1 from unit where unit.uid={table}.uid)'
            db.execute(sql)
        structure.prune(db)


def _card_rows(cursor, relative: Path):
    return retrieval_evidence.card_rows(docs, cursor, relative)


def search(query: str, limit: int = 5, scope: str = '', text_only: bool = False, check_image: bool = True, batch_rank: bool = False, refresh: bool = False) -> dict:
    """单课程问答，默认保留结构与笔记。仅需正文时 text_only=true 跳过结构和笔记，纯图片库请保留默认。evidence.status 为 needs_review 时，表示正文证据不足需复查，unverified 也不代表答案已核实。图表公式默认回看一张候选原图，可传 check_image=false 关闭。默认检测指定范围的资料变化，refresh=true 强制全库同步。batch_rank 为实验选项。context 为同一文件首条命中的相邻页，需独立核对和引用。用 source_id 对应原文件和页码，vision 和 structures 为机器观察。"""
    import anchor_qa
    result = search_index(query, limit, refresh=True if refresh else None, scope=scope, text_only=text_only, enhance=True, batch_rank=batch_rank)
    if check_image and result.get('check_page'):
        import vision_session
        with vision_session.session() as batch:
            if batch is None:
                result['warnings'].append('本地视觉已关闭或不可用，请直接核对原图。')
            else:
                anchor_qa.inspect_page(query, result, batch, sys.modules[__name__])
                if 'vision' not in result:
                    batch.reset_server()
    return result


@_managed
@source.fingerprint_session()
def search_index(query: str, limit: int = 5, refresh: bool | None = False, scope: str = '', *, text_only=False, enhance=True, batch_rank=False, timings=None) -> dict:
    index = retrieval_service.SearchIndex(
        docs=docs, db_path=DB_PATH, files=files, key=key, sync=sync,
        read_cards=_card_rows, corpus=_cached_corpus,
    )
    return retrieval_service.search_index(
        index, Scorer(_query_vector, _score, _batch_scores), query, limit, refresh, scope,
        text_only=text_only, enhance=enhance, batch_rank=batch_rank, timings=timings,
    )


def original_image(file: str, page: int, region: list[float] | None = None) -> lib.Picture:
    """日常问答需要看图时按搜索结果的相对文件名和页码取图。region 可选，按左上右下比例 0 到 1 放大局部。局部不计整页核验。"""
    p = (docs / file).resolve()
    if (
        not p.is_relative_to(docs.resolve())
        or not p.is_file()
        or p.suffix.lower() not in lib.allowed
        or not lib.visual(p)
        or not 1 <= page <= length(p)
    ):
        raise ValueError('不支持的页面')
    h = lib.key(p)
    if region is not None:
        import pages3
        data=pages3.region_image(p,page,region)
        if lib.key(p)!=h:
            raise ValueError('原件已经变化，请重新检索')
        return lib.Picture(data=data,format='png')
    picture = lib.Picture(data=lib.display(p, page, 2200), format='png')
    lib.visual_cache.viewed(p, page, h)
    return picture


def video_frame(file: str, time_ms: int) -> lib.Picture:
    """按视频相对路径和毫秒时间戳获取关键帧原图（仅复用同一时间戳且校验通过的缓存，其余按时间解码）。适用于画面疑点、[视觉主体]或需确认视频视觉细节时按需调用。"""
    from PIL import Image
    import media_v1
    import video3
    import hashlib

    p = (docs / file).resolve()
    if not p.is_relative_to(docs.resolve()) or not p.is_file() or p.suffix.lower() not in media_v1.MEDIA:
        raise ValueError('不支持的视频文件')
    t = max(0, int(time_ms))
    data = None
    with lib.db() as c:
        row = c.execute('select h,body from media_info where path=?', (str(p),)).fetchone()
        h = key(p)
        if row and row['h'] != h:
            raise ValueError('视频原件已变化，请先更新索引')
        info = json.loads(row['body']) if row and row['body'] else media_v1.probe(p)
        if not info.get('video'):
            raise ValueError('该文件不含视频轨')
        if info.get('seconds') and t >= info['seconds'] * 1000:
            raise ValueError('时间戳超出视频范围')
        ev = c.execute(
            'select frame from video_event where job=? and t=?',
            (video3.key(h), t),
        ).fetchone()
    if ev and isinstance(ev['frame'], str):
        try:
            cached = video3.image_path(ev['frame']).read_bytes()
        except (OSError, ValueError):
            pass
        else:
            if hashlib.sha256(cached).hexdigest() == ev['frame']:
                data = cached
    if data is None:
        data = video3.displayed_frame(p, info['video'][0]['index'], t)

    if key(p) != h:
        raise ValueError('读取期间视频已变化，请重试')
    with Image.open(io.BytesIO(data)) as im:
        if max(im.size) > 1920:
            im.thumbnail((1920, 1920), Image.Resampling.LANCZOS)
            buf = io.BytesIO()
            im.save(buf, 'PNG')
            data = buf.getvalue()
    return lib.Picture(data=data, format='png')


def update() -> None:
    with open_db(DB_PATH, timeout=120) as db:
        print(sync(db, vision=True, retry=True))
        count = db.execute(
            'select (select count(*) from origin)+(select count(*) from branch)'
        ).fetchone()[0]
        print('Indexed chunks:', count)


if __name__ == '__main__':
    if len(sys.argv) > 1:
        if sys.argv[1] == '--index':
            update()
        else:
            print(search(sys.argv[1]))
    else:
        import os
        import warnings

        os.environ.setdefault('PYTHONUTF8', '1')
        warnings.filterwarnings('ignore')
        from mcp_tools import create_server
        create_server(search, original_image, video_frame).run()
