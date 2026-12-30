"""Manifest, evidence, reusable cards and checkpoint storage."""
from __future__ import annotations

import collections
from contextlib import contextmanager
import functools
import io
import json
import re
import sqlite3
import time
import uuid
import zlib

from mcp.server.mcpserver import Image as Picture

from dbcore import DB_PATH, REPORTS, connect, norm_alnum, table_exists
import catalog
import adaptive_summary as adaptive
import course5
import page_reader
from page_reader import collapse_ranges as _collapse_ranges
from pages3 import *  # noqa: F401,F403 — preserve exports
import policy
import rounds
import structure
import summary_validation as validation
from summary_validation import citation_ranges, _RE_CITED_PAGE, _norm_text  # legacy exports
import usage3
import visual_cache

jobs = REPORTS
jobs.mkdir(exist_ok=True)

_RE_CHAP_START = re.compile(r'^(第.{1,8}[章篇]|Chapter +[0-9])', re.I)
_RE_CONTINUATION = re.compile(
    r'上(?:一)?(?:页|式|图|表|例|节|段)|前(?:一)?(?:页|式|图|表|例|节|段)|上述条件|续前页|接上文|'
    r'\b(?:previous|preceding)\s+(?:page|equation|figure|table|example|section)\b',
    re.I,
)
DEFAULT_STYLE = {
    'mode': '自动判断',
    'scope': '全部内容',
    'format': 'Markdown 文件 (.md)',
    'detail': '标准精讲',
    'tone': '循序讲解',
    'addons': ['重点标注', '表格对比', '易混辨析', '来源标注'],
    'custom': '',
    'studio': {},
}


@contextmanager
def db():
    conn = connect(DB_PATH, timeout=90.0, row_factory=sqlite3.Row)
    try:
        if not table_exists(conn, 'source_page'):
            structure.schema(conn)
        if not table_exists(conn, 'video_pick'):
            catalog.schema(conn)
        conn.executescript("""
        create table if not exists fresh_job(j text primary key);
        create table if not exists reuse_origin(j text,n int,source_job text,source_unit int,primary key(j,n));
        create table if not exists summary_depth(j text,n integer,tier text,primary key(j,n));
        create table if not exists job(id text primary key,goal text,mode text,scope text,created int);
        create table if not exists unit(j text,n int,name text,h text,page int,uid text,ph text,route text,why text,review int,alias int,seen int default 0,picture int default 0,card text,checked int default 0,reuse int default 0,primary key(j,n));
        create index if not exists ix_page on unit(uid,checked);
        create index if not exists ix_review_source on unit(name,h) where reuse=0 and card is not null;
        create table if not exists meter(j text,chars int,images int,px int);
        create table if not exists chapter(j text,first int,last int,title text,body text,primary key(j,first));
        create table if not exists history(j text,n int,ts int,card text);
        """)
        course5.schema(conn)
        with conn:
            yield conn
    finally:
        conn.close()


def pick(scope: str) -> list[Path]:
    folder = (docs / scope).resolve()
    if not folder.is_relative_to(docs.resolve()):
        raise ValueError('超出资料目录')
    result = [p for p in files() if p == folder or p.is_relative_to(folder)]
    if result and all(usage3.is_course(p) for p in result):
        result.sort(key=usage3.course_key)
    return result


def library(scope: str = '', offset: int = 0) -> dict:
    """列出 Documents 下文件和最近任务。"""
    names = [str(p.relative_to(docs)) for p in pick(scope) + course5.files(scope)]
    with db() as c:
        return {
            'total': len(names),
            'courses': [{'scope': k, 'name': catalog.shown(k)} for k in catalog.shelves()],
            'files': names[offset:offset + 100],
            'recent': [dict(r) for r in c.execute('select * from job order by created desc limit 12')],
        }


def manifest(c, j: str):
    job = c.execute('select * from job where id=?', (j,)).fetchone()
    if not job:
        raise ValueError('无此任务')
    return job


def get_unit(c, j: str, n: int):
    r = c.execute('select * from unit where j=? and n=?', (j, n)).fetchone()
    if not r:
        raise ValueError('单元不存在')
    return r


def source_path(r) -> Path:
    p = (docs / r['name']).resolve()
    if not p.is_relative_to(docs.resolve()) or not p.is_file() or key(p) != r['h']:
        raise ValueError('资料已变化，重新 full_start。旧任务已保留。')
    return p


def full_start(scope: str, goal: str, mode: str = '', start_page: int = 1, end_page: int = 0, force_recheck: bool = False) -> dict:
    """总结先调 summary_plan。直接全量分析时省略模式沿用已保存的严格偏好，轻量偏好须显式覆盖。页码仅限单文档。scope 是相对文件或目录，多个课程时须指定一个课程目录。默认 balanced 按风险选图，strict 逐页看图并二次复核。相同内容和目标恢复任务。默认沿用同版已核知识，要求从头核验传 force_recheck=true。先 full_prepare 再 full_read。含音视频时使用本地时间轴，strict 仅对文档逐页看图；blocked 时等待本地处理。"""
    return start_course(scope, goal, mode, start_page, end_page, force_recheck=force_recheck)


def start_course(scope, goal, mode, start_page, end_page, tiers=None, force_recheck=False):
    if force_recheck:
        mode, tiers = 'strict', None
    if not mode:
        saved = load_style()['mode']
        if saved == '轻量直读':
            raise ValueError('已预设轻量直读，请用 summary_plan 或明确指定全量模式')
        mode = 'strict' if saved == '严格全图' else 'balanced'
    if mode not in ('balanced', 'strict') or not goal.strip():
        raise ValueError('mode/goal')
    catalog.boundaries(scope)
    rows = []
    documents = pick(scope)
    with db() as c:
        clips, blocks, waiting = course5.build(c, scope, documents)
    if waiting:
        return {'blocked': True, 'pending_local': waiting, 'reason': '请等待本地索引完成，当前未建立部分任务'}

    for p in documents:
        h = key(p)
        k = length(p)
        if not k:
            raise ValueError('空文档或加密文档 ' + p.name)
        rel_name = str(p.relative_to(docs))
        rows.extend((rel_name, h, i) for i in range(1, k + 1))
    if start_page != 1 or end_page:
        if clips or len(documents) != 1 or not 1 <= start_page <= (end_page or len(rows)) <= len(rows):
            raise ValueError('请限定单文档的有效页码区间')
        rows = rows[start_page - 1:end_page or None]
    rows.extend(clips)
    if not rows:
        raise ValueError('指定范围没有支持的文件')

    clean_goal = goal.strip()
    identity: list = [clean_goal, mode, rows]
    if tiers:
        if len(tiers) != len(rows) - len(clips):
            raise ValueError('资料范围已变化，请重新规划')
        identity.append(['adaptive-v1', tiers])
    if blocks:
        identity.extend([scope, [x['uid'] for x in blocks.values()]])
    if force_recheck:
        identity.append(['fresh', uuid.uuid4().hex])
    j = sha(packed(identity))[:20]

    with db() as c:
        c.execute('insert or ignore into job values(?,?,?,?,?)', (j, clean_goal, mode, scope, int(time.time())))
        c.executemany(
            'insert or ignore into unit(j,n,name,h,page) values(?,?,?,?,?)',
            [(j, n, *v) for n, v in enumerate(rows, 1)],
        )
        if force_recheck:
            c.execute('insert into fresh_job values(?)', (j,))
        if tiers:
            c.executemany('insert or ignore into summary_depth values(?,?,?)',
                          [(j, i, tier) for i, tier in enumerate(tiers, 1)])
        if blocks:
            course5.attach(c, j, clean_goal, mode, scope, rows, blocks)

    answer = full_status(j)
    if not answer['brief_available']:
        with db() as c:
            answer['local_chapters'] = rounds.guide(c, scope)
    answer['output_style'] = load_style()
    return answer


def stale_reuse(c, job):
    """A revised or reopened source review must not silently certify its copies."""
    return [r[0] for r in c.execute("""
        select u.n from reuse_origin o join unit u on u.j=o.j and u.n=o.n
        left join unit src on src.j=o.source_job and src.n=o.source_unit
        where u.j=? and u.reuse=1 and (src.checked is not 1 or src.card is not u.card
              or src.uid is not u.uid or src.h is not u.h or src.name is not u.name or src.page is not u.page)
        order by u.n""", (job,))]


def full_status(job: str) -> dict:
    """恢复任务，查看尚缺页、仍有疑点的卡片 unresolved、原文字符数和图片像素。复核完成不代表疑点消除。非账单。"""
    with db() as c:
        m = manifest(c, job)
        data: dict = {'job': job, 'goal': m['goal'], 'mode': m['mode']}
        rows = c.execute(
            'select n,uid,route,alias,seen,picture,card is not null written,review,checked,reuse,'
            ' length(trim(json_extract(card,\'$.doubts\')))>0 uncertain from unit where j=? order by n',
            (job,),
        ).fetchall()
        data.update(
            total=len(rows),
            duplicates=sum(bool(r['alias']) for r in rows),
            reused=sum(r['reuse'] for r in rows),
            routes=dict(collections.Counter(r['route'] or 'pending' for r in rows)),
        )
        for k, test in (
            ('prepare', lambda r: not r['uid']),
            ('analysis', lambda r: r['uid'] and not r['alias'] and not r['written']),
            ('review', lambda r: r['written'] and r['review'] and not r['checked']),
        ):
            ns = [r['n'] for r in rows if test(r)]
            data[k] = {'pending': len(ns), 'next': ns[:8]}
        # A reviewed card may still contain explicitly unresolved questions.
        uncertain = [r['n'] for r in rows if r['uncertain'] and not r['alias']]
        data['unresolved'] = dict(count=len(uncertain), units=uncertain[:8])
        data['input'] = dict(
            c.execute(
                'select coalesce(sum(chars),0) characters,coalesce(sum(images),0) images,coalesce(sum(px),0) pixels from meter where j=?',
                (job,),
            ).fetchone()
        )
        data['input'].update(usage3.stats(c, job))
        data['media'] = course5.coverage(c, job)
        prior = c.execute('select signature from course_final where j=?', (job,)).fetchone()
        stale = stale_reuse(c, job)
        if stale:
            data.update(stale_reuse=stale, action='来源卡片已更新，请对这些单元 revisit 重新核验')
        data['brief_available'] = bool(not stale and prior and prior[0] == course5.signature(c, job))
        if data['brief_available']:
            try:
                course5.validate(c, m)
            except (ValueError, OSError):
                data.update(brief_available=False, source_changed=True)
        return data


ReviewedPage = collections.namedtuple('ReviewedPage', 'row strict same_scope image_checked')


def reviewed_pages(c, scope_rows, job=''):
    """Only original evidence can certify a review. Never promote a copied card."""
    sources, result, seen = {}, {}, set()
    for name, h in {(v[0], v[1]) for v in scope_rows}:
        for r in c.execute("""
            select u.*, f.signature, coalesce(d.tier,t.mode) as depth
            from unit u join job t on t.id=u.j
            left join summary_depth d on d.j=u.j and d.n=u.n
            left join course_final f on f.j=u.j
            where u.name=? and u.h=? and u.j<>? and u.reuse=0 and u.card is not null
                  and u.alias is null and u.route in ('image','text')
            order by u.rowid desc""", (name,h,job)):
            k = (name,h,r['page'])
            if k in seen:
                continue
            seen.add(k)
            if not r['checked'] or not r['uid']:
                continue
            card = json.loads(r['card'])
            if card.get('doubts') or not card.get('note'):
                continue
            if r['j'] not in sources:
                valid = bool(r['signature'] and r['signature'] == course5.signature(c,r['j']))
                same = valid and scope_rows == [tuple(v) for v in c.execute(
                    'select name,h,page from unit where j=? order by n', (r['j'],))]
                sources[r['j']] = valid, same
            valid, same = sources[r['j']]
            strict = valid and r['depth']=='strict' and r['review']
            # A balanced image review is sufficient for balanced work only.
            image_checked = valid and r['route']=='image' and r['review']
            if card.get('portable') is True or (same and (strict or image_checked)):
                result[k] = ReviewedPage(r, bool(strict), same, bool(image_checked))
    return result


def _use_review(c, row, old, obj):
    updated = c.execute("""update unit set uid=?,ph=?,route=?,why=?,review=?,card=?,checked=1,reuse=1
                           where j=? and n=? and uid is null""",
                        (obj['uid'], obj['ph'], old['route'], '复用已核知识卡；' + (old['why'] or ''),
                         old['review'], old['card'], row['j'], row['n']))
    if updated.rowcount:
        c.execute('insert or replace into reuse_origin values(?,?,?,?)',
                  (row['j'],row['n'],old['j'],old['n']))
    c.commit()


def full_prepare(job: str, amount: int = 24, allow_image_fallback: bool = False) -> dict:
    """千问整页提取和复查。循环至 prepare.pending=0。blocked=true 时保留任务，稍后重试，避免紧密轮询。仅允许直接改用大批原图时传 allow_image_fallback=true。"""
    import vision_session
    vision_session.shutdown()
    with db() as c, Batch() as batch:
        m = manifest(c, job)
        depths = dict(c.execute('select n,tier from summary_depth where j=?', (job,)))
        rows = c.execute(
            'select * from unit where j=? and uid is null order by n limit ?',
            (job, min(80, max(1, amount))),
        ).fetchall()
        fresh = c.execute('select 1 from fresh_job where j=?', (job,)).fetchone()
        scope_rows = [tuple(x) for x in c.execute('select name,h,page from unit where j=? order by n', (job,))]
        prior_pages = {} if fresh or not rows else reviewed_pages(c, scope_rows, job)
        started = time.monotonic()
        blocked = ''

        for r in rows:
            if time.monotonic() - started > 55:
                break
            p = source_path(r)
            obj = extract(p, r['page'])
            uid, n = obj['uid'], r['n']
            strict = m['mode'] == 'strict' or depths.get(n) == 'strict'
            continuation = bool(_RE_CONTINUATION.search(obj['text']))
            prior = prior_pages.get((r['name'], r['h'], r['page']))
            if prior and (uid != prior.row['uid'] or (continuation and not prior.same_scope)):
                prior = None
            if (prior and (prior.strict or (not strict and prior.image_checked))
                    and (not obj['visual'] or prior.row['route'] == 'image')):
                _use_review(c, r, prior.row, obj)
                continue
            alias_row = None if strict or continuation else c.execute(
                'select n from unit where j=? and uid=? and alias is null order by n limit 1',
                (job, uid),
            ).fetchone()
            alias = alias_row[0] if alias_row else None
            rev = 0

            if alias and depths.get(alias) != depths.get(n):
                alias = None
            if alias:
                route = 'duplicate'
                reasons = [f'同内容，沿用 {alias}']
            else:
                visual, check = rounds.preferred(c, uid)
                if not strict and policy.decide(c, p, r['page'], obj, visual, check)['action'] == 'local':
                    if not batch.port and 'qwen' not in batch.failed:
                        try:
                            from idle_index import gpu

                            if gpu()[1] < (7150 if batch.model == '9B' else 4700):
                                if not allow_image_fallback:
                                    blocked = '当前可用显存不足，已保留进度。等待本地复查或显存释放后，用同一任务号继续。'
                                    break
                                batch.failed.add('qwen')
                                batch.errors.append('显存不足，待核页改用原图')
                        except ImportError:
                            pass
                    if 'qwen' not in batch.failed:
                        if not visual:
                            try:
                                import rag

                                body = first_pass(p, r['page'], uid, batch)
                                if body:
                                    source_path(r)
                                    if not table_exists(c, 'outline'):
                                        structure.schema(c)
                                    with c:
                                        structure.remember(c, p, r['h'], r['page'], obj)
                                    structure.store(c, p, r['h'], r['page'], uid, body, rag.vector, lambda: None, model=f'Qwen3.5-{batch.model}/v6')
                                    visual, check = rounds.preferred(c, uid)
                            except ValueError as exc:
                                batch.errors.append(str(exc))
                        if visual and visual['state'] == 'candidate' and policy.decide(c, p, r['page'], obj, visual, check)['action'] == 'local':
                            source_path(r)
                            try:
                                rounds.review_page(c, batch, uid, p, r['page'], visual, ev=obj)
                            except RuntimeError as exc:
                                batch.failed.add('qwen')
                                batch.errors.append(str(exc))
                            check = rounds.audit(c, uid)
                            if not check and not batch.errors:
                                batch.errors.append('独立复查无输出，改用原图')
                    if not allow_image_fallback and 'qwen' in batch.failed:
                        err = batch.errors[-1] if batch.errors else '本地模型不可用'
                        if '长度上限' in err or '400' in err:
                            batch.failed.discard('qwen')
                        else:
                            blocked = '千问暂不可用，已保留进度。' + err[:150]
                            break

                dec = policy.decide(c, p, r['page'], obj, visual, check, strict=strict)
                if dec['action'] == 'local' and not allow_image_fallback:
                    blocked = '待本地核验，保留进度。' + dec['reason']
                    break
                route = 'text' if dec['action'] == 'text' else 'image'
                if depths.get(n) == 'lite' and (route == 'image' or dec.get('formula_level') or continuation):
                    c.execute("update summary_depth set tier='balanced' where j=? and n=?", (job, n))
                    depths[n] = 'balanced'
                rev = int(strict or route == 'image' or (not obj['visual'] and bool(mathpat.search(obj['text']))))
                reasons = [dec['reason'] or dec['basis']]
                if obj['ph']:
                    ph_int = int(obj['ph'], 16)
                    for old in c.execute('select n,ph from unit where j=? and ph!="" and n<? order by n desc limit 30', (job, n)):
                        if (ph_int ^ int(old['ph'], 16)).bit_count() <= 4:
                            reasons.append(f'相似页 {old["n"]}，检查增量')
                            break
                if (
                    not strict
                    and route == 'image'
                    and visual
                    and not obj.get('bad')
                    and not obj.get('error')
                    and not mathpat.search(visual['body'])
                    and not any('相似页' in x for x in reasons)
                    and (rounds.structure_only(c, uid, visual, check) or rounds.minor_wording(c, uid, visual, check))
                ):
                    rev = 0
                    reasons.append('对照整图核实差异，仍有疑点请写入 doubts')
                if dec.get('formula_level'):
                    reasons.append('公式等级' + dec['formula_level'])
                if continuation:
                    reasons.append('依赖前文，独立核对适用条件')
                if not strict and not continuation and route == 'text' and '抽检' not in reasons and dec.get('formula_level') != 'R2':
                    if prior and prior.row['route']=='text':
                        _use_review(c, r, prior.row, obj)
                        continue

            c.execute(
                'update unit set uid=?,ph=?,alias=?,route=?,why=?,review=?,card=null,checked=0,reuse=0 where j=? and n=? and uid is null',
                (uid, obj['ph'], alias, route, '；'.join(reasons), rev, job, n),
            )
            c.commit()

    result = dict(full_status(job), fallback=batch.errors)
    if blocked:
        result.update(blocked=True, reason=blocked, retry_after_seconds=60)
    return result


def meter(c, j: str, packet) -> None:
    text = packed(packet).decode('utf-8')
    usage3.record(c, j, content=text)
    c.execute('insert into meter values(?,?,0,0)', (j, len(text)))


def full_read(job: str, start: int, amount: int = 6, stage: str = 'analysis') -> dict:
    """analysis 逐页读结构和原始证据，compare_excerpt 是两轮首处差异摘录，按原图判断。color_emphasis 是千问识别的[字色,对应正文]，不代表考点。candidate_outline 为本地候选，按 required 整图核验，只依据资料，禁止课外补写；review 仅返回风险待复核页。source 强制查全文，outline 读知识目录，cards 读已存卡片。brief 读缓存综述与章节，connections 遍历跨文件或章节同名概念候选，非因果结论。视频默认只读本地音画时间轴；repeat_lines 编号在本单元内展开。按 next 游标继续。"""
    if stage not in ('analysis', 'review', 'source', 'outline', 'cards', 'brief', 'connections'):
        raise ValueError('stage')
    out = []
    next_n = None
    chars = 0
    with db() as c:
        m = manifest(c, job)
        if start < 1:
            raise ValueError('单元从 1 开始')
        if stage in ('brief', 'connections'):
            result = course5.brief(c, m, start, amount, stage)
            meter(c, job, result)
            return result

        depths = dict(c.execute('select n,tier from summary_depth where j=?', (job,)))
        clip_cache: dict = {}
        max_items = min(40 if stage == 'outline' else 12, max(amount, 1))
        for r in c.execute('select * from unit where j=? and n>=? order by n', (job, start)):
            n = r['n']
            if stage == 'analysis' and (r['card'] or r['alias']):
                continue
            if stage == 'review' and (not r['card'] or not r['review'] or r['checked']):
                continue
            if stage == 'analysis' and out and r['uid'] and r['route'] == 'text' and not r['alias']:
                body = rounds.extract(c, r['uid']).lstrip('- ') or extract(source_path(r), r['page'])['text']
                if _RE_CHAP_START.match(body):
                    next_n = n
                    break
            if not r['uid'] or len(out) >= max_items or chars >= 11000:
                next_n = n
                break
            p = source_path(r)
            if r['route'] == 'media':
                item = course5.media_item(c, r, course5.clip(c, r, clip_cache), stage)
                out.append(item)
                chars += len(packed(item).decode('utf-8'))
                continue

            item: dict = {'unit': n, 'file': r['name'], 'page': r['page']}
            depth = depths.get(n, m['mode'])
            if depths:
                item['depth'] = depth
                if depth == 'lite' and stage == 'analysis':
                    item['compact'] = '普通正文可只交 unit 和 summary（一句实质要点）；公式、例题或疑点交完整卡'
            if depth == 'strict':
                adaptive.review_task(item, stage)
            saved_card = json.loads(r['card']) if r['card'] else None
            if stage in ('outline', 'cards'):
                item.update(duplicate=r['alias'], topics=saved_card['points'] if saved_card else [])
                if stage == 'cards' and saved_card:
                    item['card'] = saved_card
                elif r['reuse'] and saved_card:
                    item['cached'] = saved_card['note']
                if saved_card and saved_card['doubts']:
                    item['doubts'] = saved_card['doubts']
            else:
                info = extract(p, r['page'])
                if stage == 'review' and depth == 'strict' and saved_card:
                    comparison = validation.fact_audit('\n'.join([saved_card['note'], *saved_card['points']]))
                    if not info.get('bad') and info['text']:
                        comparison.add(info['text'], dict(unit=n, file=r['name'], page=r['page']))
                    item['cross_check'] = comparison.result()
                    item['cross_check']['formula_conflicts'] = policy.changed_equations(
                        policy.equation_ids(info['text']), '\n'.join(saved_card['formulas']))
                if r['page'] > 1 and _RE_CONTINUATION.search(info['text']):
                    # A navigation hint, not proof that the antecedent is on that page.
                    prior = c.execute(
                        'select n from unit where j=? and n=? and name=? and h=? and page=?',
                        (job, n-1, r['name'], r['h'], r['page']-1),
                    ).fetchone()
                    if prior:
                        item['previous_unit'] = prior[0]
                if stage == 'source' or r['route'] == 'text':
                    item['text'] = info['text']
                elif r['route'] == 'image':
                    item['required'] = 'page_image'
                    if info['extra']:
                        item['notes'] = info['extra']
                    if '抽检' in r['why'] and stage == 'review':
                        item['compare'] = rounds.extract(c, r['uid']) or info['text']

                if stage in ('analysis', 'source') or (stage == 'review' and r['route'] == 'text'):
                    vis = structure.details(c, r['uid'])
                    if vis and vis['body']:
                        if stage == 'analysis' and '两轮文字或顺序有差异' in r['why']:
                            diff = rounds.difference(c, r['uid'], vis)
                            if diff:
                                item['compare_excerpt'] = diff
                        marks = rounds.tags(c, r['uid'], vis)
                        if marks:
                            item['color_emphasis'] = marks
                        if not info['native'] or rounds.prose(info['native']) == rounds.prose(vis['body']):
                            item.pop('text', None)
                            if info['extra']:
                                item['notes'] = info['extra']
                        item['verified_outline' if vis['state'] == 'verified' else 'candidate_outline'] = vis['body']
                match = re.search('公式等级(R[0-3])', r['why'] or '')
                if match:
                    item['formula_level'] = match[1]
                    if match[1] == 'R2' and r['route'] == 'text' and visual(p):
                        item['formula_context'] = 'reason 填同页消歧原文至少6字；依据不足先 page_image，仍不明标 doubts'
                if r['why']:
                    item['why'] = r['why']
                if r['alias']:
                    item['same_as'] = r['alias']
                if stage in ('review', 'source') and saved_card:
                    item['saved'] = saved_card
                if stage != 'source':
                    c.execute('update unit set seen=? where j=? and n=?', (2 if stage == 'review' else 1, job, n))
            out.append(item)
            chars += len(packed(item).decode('utf-8'))

        result = {'units': out, 'next': next_n}
        meter(c, job, result)
        return result


def page_image(job: str, unit: int, region: list[float] | None = None, focus: bool = False, original: bool = False) -> Picture:
    """整页回查。original=true 调高分辨率，region 可按左上右下比例 0 到 1 放大局部，不替代整页核验。"""
    with db() as c:
        r = get_unit(c, job, unit)
        p = source_path(r)
        if not visual(p):
            raise ValueError('文字段请用 full_read')
        if region is not None:
            from pages3 import region_image
            data = region_image(p,r['page'],region)
            if source_path(r)!=p:
                raise ValueError('原件已经变化，请重新核对')
        else:
            data = display(p, r['page'], 3600 if original else 2200)
        with Image.open(io.BytesIO(data)) as im:
            if region is None:
                c.execute('update unit set picture=case when card is null then 1 else 2 end where j=? and n=?', (job, unit))
            usage3.record(c, job, image=im)
            c.execute('insert into meter values(?,0,1,?)', (job, im.width * im.height))
        return Picture(data=data, format='png')


def local_check(job: str, unit: int) -> dict:
    """选用。疑难页查本机千问整页辨认结果，不作为原始依据。"""
    import vision_session
    vision_session.shutdown()
    with db() as c, Batch() as batch:
        r = get_unit(c, job, unit)
        if r['route'] == 'media':
            return course5.media_item(c, r, course5.clip(c, r, {}), 'source')
        p = source_path(r)
        page_no = r['page']
        obj = extract(p, page_no)
        if not obj['visual']:
            raise ValueError('仅支持图片页')
        hint_path = store / f'{obj["uid"]}.hint'
        if not hint_path.exists():
            hint = batch.qwen(display(p, page_no, 1400), True)
            if hint:
                atomic(hint_path, hint.encode('utf-8'))
        unverified = hint_path.read_text('utf-8') if hint_path.exists() else None
        ans = {
            'check_numbers_negation': bool(usage3.is_course(p) and unverified is not None and usage3.watch(obj['text'], unverified)),
            'unverified': unverified,
            'errors': batch.errors,
        }
        vis = structure.details(c, r['uid'])
        if vis:
            ans['local_outline'] = vis
        meter(c, job, ans)
        return ans


def full_save(
    job: str,
    unit: int,
    stage: str,
    note: str,
    points: list[str],
    chapter: str = '',
    formulas: list[str] | None = None,
    links: list[str] | None = None,
    doubts: str = '',
    portable: bool = False,
    reason: str = '',
) -> dict:
    """保存 analysis 或 review 完整卡。points 写原子知识点，非教学页可空但须填 reason。formulas 写公式及条件，links 为关联概念，doubts 记录疑点。portable 仅限独立完整、脱离上下文可复用的事实。"""
    if stage not in ('analysis', 'review') or not note.strip():
        raise ValueError('需写明阶段和笔记')
    points = list(dict.fromkeys(x.strip() for x in points if x.strip()))
    if not points and not reason.strip():
        raise ValueError('知识点为空必须写明原因')
    if any(policy.flat_fractions(f) for f in formulas or []):
        raise ValueError(policy.FORMULA_GUIDE)
    with db() as c:
        c.execute('begin immediate')
        m = manifest(c, job)
        strict = m['mode'] == 'strict' or bool(c.execute(
            "select 1 from summary_depth where j=? and n=? and tier='strict'", (job, unit)).fetchone())
        r = get_unit(c, job, unit)
        p = source_path(r)
        if r['alias'] or not r['uid']:
            raise ValueError('请先预处理并在原始单元上保存')
        is_review = stage == 'review'
        if is_review and not r['card']:
            raise ValueError('缺初稿')
        if r['seen'] != (2 if is_review else 1):
            raise ValueError('请先按对应阶段 full_read')
        if r['route'] == 'image' and r['picture'] != (2 if is_review else 1):
            raise ValueError('请先调用 page_image 核对该轮完整原图')
        if r['card']:
            c.execute('insert into history values(?,?,?,?)', (job, unit, time.time_ns(), r['card']))

        if r['route'] == 'media':
            x = course5.clip(c, r, {})
            source_text = ' '.join(t[4] for t in x['rows'])
        else:
            source_text = extract(p, r['page'])['text']
        if strict and is_review and r['route'] != 'media':
            verify = validation.fact_audit('\n'.join([note, *points]))
            if not extract(p, r['page']).get('bad'):
                verify.add(source_text, dict(unit=unit, file=r['name'], page=r['page']))
            issues = verify.result()['fact_conflicts']
            if issues and not doubts.strip():
                issue = issues[0]
                raise ValueError(f"复核发现事实差异：原文 {issue['expected']}，卡片 {issue['actual']}。修正或在 doubts 说明原图依据。")
        # Compare only with this unit's source, never a generated outline.
        formula_warning = ''
        if formulas and source_text and r['route'] != 'media':
            from anchor_qa import formula_disagreements
            changes = formula_disagreements(source_text, '\n'.join(formulas))
            symbols = [x['symbol'] for x in changes
                       if len(x['indexed']) == 1 and
                       {policy.equation_key(v) for v in x['indexed']} != {policy.equation_key(v) for v in x['observed']}]
            reviewed = (is_review and reason.strip() and not doubts.strip()
                        and '公式写法与本单元原文不同' in json.loads(r['card']).get('doubts', ''))
            if symbols and not reviewed:
                formula_warning = '公式写法与本单元原文不同，请核对条件和等价性：' + '、'.join(symbols)
                if formula_warning not in doubts:
                    doubts = '\n'.join(filter(None, [doubts, formula_warning]))
        source_text += ' ' + (structure.details(c, r['uid']) or {}).get('body', '')
        why_text = r['why'] or ''
        if '公式等级R3' in why_text and not visual(p) and not doubts.strip():
            raise ValueError('纯文本公式残缺，无对应原图。请在 doubts 标明原文疑点，勿猜测补写')
        if '公式等级R2' in why_text and r['route'] == 'text' and not is_review and not r['picture']:
            if not policy.context_supported(reason, source_text):
                if visual(p) or not doubts.strip():
                    raise ValueError('R2 请在 reason 引用同页消歧原文至少6字，或先 page_image；纯文字未解标 doubts')
        if (mathpat.search(source_text) or '数学' in r['why']) and not formulas and not reason.strip():
            raise ValueError('检测到公式或定理，请记录公式或填写无公式原因')

        card = {
            'note': note,
            'points': points,
            'chapter': chapter,
            'formulas': formulas or [],
            'links': links or [],
            'doubts': doubts,
            'portable': portable,
            'reason': reason,
        }
        imaged_in_analysis = not is_review and r['picture'] == 1
        if is_review:
            needs = int(bool(r['review'] or doubts.strip() or formulas or portable))
            done_checked = 1
        elif strict:
            needs = int(bool(r['review'] or doubts.strip() or formulas or portable))
            done_checked = 0
        elif imaged_in_analysis:
            must_review = bool(doubts.strip() or portable or '抽检' in why_text or '主动回查' in why_text)
            needs = int(must_review)
            done_checked = 0 if must_review else 1
        else:
            unknown = formulas and '公式等级' not in why_text
            needs = int(bool(r['review'] or doubts.strip() or unknown or portable))
            done_checked = 0
            if r['route'] == 'text' and visual(p) and (doubts.strip() or unknown):
                needs = 1
                c.execute("update unit set route='image' where j=? and n=?", (job, unit))

        c.execute(
            'update unit set card=?,checked=?,review=?,reuse=0,seen=0,picture=0 where j=? and n=?',
            (packed(card).decode('utf-8'), done_checked, needs, job, unit),
        )
        c.execute('delete from chapter where j=? and first<=? and last>=?', (job, unit, unit))
        return {
            'unit': unit,
            'next': 'review' if needs and not is_review else 'done',
            'visually_verified_in_analysis': bool(imaged_in_analysis and done_checked),
            'formula_warning': formula_warning,
        }


def save_batch(job: str, stage: str, cards: list[dict]) -> dict:
    """同文件连续页可传 {chapter,note,parts:[{unit,points,formulas},…]}，共同推导写 note，各页保留对应要点和公式。depth=lite 可交 unit 和 summary。每次至多 12 张，字段同 full_save 去掉 job,stage。复核无修改只传 {"unit":1,"accept":true}。逐条提交，返回具体漏项。公式差异列在 warnings 和 doubts，核实为等价变形可在复核卡 reason 中说明并清除疑点。"""
    if any(isinstance(card, dict) and 'parts' in card for card in cards):
        with db() as c:
            for group in cards:
                if not isinstance(group, dict) or 'parts' not in group:
                    continue
                expanded = adaptive.expand([group])
                rows = [get_unit(c, job, part['unit']) for part in expanded]
                if any(r['name'] != rows[0]['name'] or r['route'] == 'media' for r in rows):
                    raise ValueError('跨页卡必须来自同一文档的连续页')
        cards = adaptive.expand(cards)
    if not 1 <= len(cards) <= 12:
        raise ValueError('一次1至12张卡')
    ok = []
    retry = []
    warnings = []
    seen = set()
    for entry in cards:
        unit = entry.get('unit') if isinstance(entry, dict) else None
        try:
            if type(unit) is not int or unit < 1:
                raise ValueError('unit 应为正整数')
            if unit in seen:
                raise ValueError('同一批次的单元不能重复，已保留前一张')
            data = dict(entry)
            n = data.pop('unit')
            if 'summary' in data:
                with db() as c:
                    allowed = c.execute("select 1 from summary_depth where j=? and n=? and tier='lite'",
                                        (job, n)).fetchone()
                short = data.get('summary')
                if not allowed or stage != 'analysis' or len(data) != 1 or not isinstance(short, str):
                    raise ValueError('仅自动模式普通页可用 unit、summary 简记')
                data = dict(note=short, points=[short])
            accept = data.pop('accept', False)
            if type(accept) is not bool:
                raise ValueError('accept 应为布尔值')
            if accept:
                if stage != 'review' or data:
                    raise ValueError('仅可接受无修改的复核卡')
                with db() as c:
                    original = get_unit(c, job, n)['card']
                    if not original:
                        raise ValueError('没有草稿')
                    data = json.loads(original)
            for name in ('points', 'formulas', 'links'):
                if name in data and (not isinstance(data[name], list) or not all(isinstance(t, str) for t in data[name])):
                    raise ValueError(f'{name} 应为字符串数组')
            for name in ('note', 'chapter', 'reason', 'doubts'):
                if name in data and not isinstance(data[name], str):
                    raise ValueError(f'{name} 应为字符串')
            if not isinstance(data.get('portable', False), bool):
                raise ValueError('portable 应为布尔值')
            saved = full_save(job, n, stage, **data)
            if saved and saved.get('formula_warning'):
                warnings.append(dict(unit=n, warning=saved['formula_warning']))
            ok.append(n)
            seen.add(n)
        except (ValueError, TypeError, KeyError) as exc:
            retry.append({'unit': unit, 'error': str(exc)})
        except sqlite3.OperationalError as exc:
            retry.append({'unit': unit, 'error': '数据库写入未确认，请核对任务进度后重试：' + str(exc)[:120]})
    return {'saved': ok, 'retry': retry, 'warnings': warnings}


def chapter_save(job: str, first: int, last: int, title: str, body: str) -> dict:
    """写入按逻辑章节组织的复习正文。范围不得交叉。卡片明细另附，不需重复输出。"""
    with db() as c:
        manifest(c, job)
        get_unit(c, job, first)
        get_unit(c, job, last)
        if first > last or not title.strip() or not body.strip():
            raise ValueError('章节范围或正文错误')
        if c.execute(
            'select 1 from chapter where j=? and first<>? and last>=? and first<=?',
            (job, first, first, last),
        ).fetchone():
            raise ValueError('范围重叠')
        c.execute('insert or replace into chapter values(?,?,?,?,?)', (job, first, last, title, body))
    return {'saved': title}


def _report_style(c, j, plan_id):
    from study_studio import bound_style
    if c.execute("select 1 from sqlite_master where type='table' and name='summary_plan'").fetchone():
        if plan_id:
            row = c.execute('select data from summary_plan where id=?', (plan_id,)).fetchone()
        else:
            row = c.execute("select data from summary_plan where json_extract(data,'$.job')=? "
                            "order by rowid desc limit 1", (j['id'],)).fetchone()
        if row:
            plan = json.loads(row[0])
            if plan.get('job') == j['id']:
                return plan['style']
    if plan_id:
        raise ValueError('归纳计划与当前任务不匹配')
    return bound_style(j['scope'], load_style())


def full_report(job: str, overview: str = '', relations: list[dict] | None = None, plan_id: str = '') -> dict:
    """空 overview 输出进度和漏项。最终综述可附 relations，每项 claim 为基于证据的跨章关联，units 至少两个已分析单元号。最终传入综述，传本次 plan_id 按计划添加章节、知识点、公式和疑点，仅勾选来源标注时附出处和重复映射。未完成必需步骤会拦截。"""
    with db() as c:
        j = manifest(c, job)
        is_final = bool(overview.strip())
        style = _report_style(c, j, plan_id)
        show_sources = not is_final or '来源标注' in style['addons']
        if relations is not None and not is_final:
            raise ValueError('关联需随最终综述保存')
        if is_final:
            course5.validate(c, j)
            stale = stale_reuse(c, job)
            if stale:
                return dict(blocked=True, pending=stale, reason='来源卡片已更新，请对这些单元 revisit 重新核验')

        clips = {r['n']: r for r in c.execute('select * from course_clip where j=?', (job,))}
        rows = c.execute('select * from unit where j=? order by n', (job,)).fetchall()
        sections = c.execute('select * from chapter where j=? order by first', (job,)).fetchall()

        missing = []
        uncertain = []
        points = collections.defaultdict(list)
        formulas = collections.defaultdict(list)
        detail = []
        aliases = []
        covered: set[int] = set()
        key_pages = []

        pages_by_file = collections.defaultdict(list)
        row_paths = {}
        for r in rows:
            p = source_path(r)
            row_paths[r['n']] = p
            if r['route'] != 'media':
                pages_by_file[p].append(r['page'])
        cues_map = {p: bulk_cues(p, sorted(set(pgs))) for p, pgs in pages_by_file.items()}

        for r in rows:
            n = r['n']
            p = row_paths[n]
            ref = f"{r['name']} · {'页' if visual(p) else '段'} {r['page']}"
            if n in clips:
                ref = f"{r['name']} · {course5.interval(clips[n])}"
                if clips[n]['risks']:
                    uncertain.append(f"- 单元 {n} · 本地记录提示 {clips[n]['risks']}")
            a = rows[r['alias'] - 1] if r['alias'] else r
            if not a['card'] or (a['review'] and not a['checked']):
                missing.append(n)
            if r['alias']:
                aliases.append(f"- {n} · {ref} → 单元 {r['alias']}")
                continue
            if not r['card']:
                continue

            card = json.loads(r['card'])
            if card['doubts']:
                uncertain.append(f"- 单元 {n} · {card['doubts']}")
            for k in card['points']:
                points[k].append(str(n))
            for k in card['formulas']:
                formulas[k].append(str(n))

            cue = cues_map.get(p, {}).get(r['page'], {})
            anchor_reasons = []
            if 'pure_image' in cue.get('flags', []):
                anchor_reasons.append('pure_image')
            if cue.get('badges'):
                anchor_reasons.append('badge:' + ','.join(cue['badges']))
            if card['formulas']:
                anchor_reasons.append('formula')
            if card['doubts']:
                anchor_reasons.append('doubts')
            if anchor_reasons:
                key_pages.append({'unit': n, 'file': r['name'], 'page': r['page'], 'reasons': anchor_reasons})

            marker = (
                '复用已核事实' if r['reuse']
                else '已复核' if (r['checked'] and r['review'])
                else '原图已核' if (r['checked'] and r['route'] == 'image')
                else '待复核' if r['review']
                else '单次分析'
            )
            if n in clips:
                marker = f'本地音画记录 · {marker}'
            if show_sources:
                detail.append(f'### {n} · {ref} · {marker}')
            detail.extend([card['chapter'], card['note']])
            if card['links']:
                detail.append('关联概念　' + '、'.join(card['links']))
            if show_sources and card['reason']:
                detail.append(card['reason'])

        lessons = []
        for row in sections:
            lessons.extend([f"## {row['title']}", row['body']])
            if show_sources:
                lessons.append(f"来源单元 {row['first']}–{row['last']}")
            covered.update(range(row['first'], row['last'] + 1))
        gaps = sorted(set(range(1, len(rows) + 1)) - covered) if sections else []
        if is_final and (missing or gaps):
            return {'blocked': True, 'pending': missing, 'chapter_gaps': gaps}

        lines = [f"# {j['goal']}", overview]
        if show_sources:
            lines.append(f"共 {len(rows)} 个来源单元，合并重复内容 {len(aliases)} 处，沿用历史卡片 {sum(r['reuse'] for r in rows)} 张，待核对疑点 {len(uncertain)}。")
        if missing:
            lines.append('未完成单元　' + ','.join(map(str, missing)))
        lines.extend(lessons)
        confirmed = course5.relation_data(c, job, relations) if is_final else []
        if confirmed:
            lines.extend([
                '## 跨章节归纳与来源' if show_sources else '## 跨章节归纳',
                *(
                    x['claim'] + '\n\n' + '；'.join(f'单元 {n} · {v}' for n, v in zip(x['units'], x['sources']))
                    if show_sources else x['claim'] for x in confirmed
                ),
            ])
        cross = course5.connections(c, job)
        if show_sources and cross:
            lines.extend([
                '## 跨章节或文件的共同概念（候选）',
                *(f"- {x['term']} · 单元 " + ', '.join(map(str, x['units'])) for x in cross),
            ])
        if clips:
            lines.append('音视频按本地数据库时间轴归纳，时间为分段或关键帧采样点，未逐帧核验。')
        if uncertain:
            lines.append('## 待核对')
            lines.extend(v if show_sources else re.sub(r'^- 单元 \d+ · ', '- ', v) for v in uncertain)
        for label, idx in (('知识点索引', points), ('公式与适用条件', formulas)):
            if idx:
                lines.extend([f'## {label}', *(f"- {k}　〔单元 {', '.join(v)}〕" if show_sources else f"- {k}" for k, v in idx.items())])
        if show_sources or not sections:
            lines.extend(['## 逐页分析与来源' if show_sources else '## 详细讲解', *detail])
        if show_sources and aliases:
            lines.extend(['## 重复页来源', *aliases])

        content = '\n\n'.join(x for x in lines if x)
        if is_final:
            issue = validation.output_issue(style, content)
            if issue:
                return dict(blocked=True, reason=issue, pending=missing, chapter_gaps=gaps)
        folder = jobs / job
        folder.mkdir(exist_ok=True)
        path = folder / ('报告.md' if is_final else '进度.md')
        if is_final and path.exists():
            atomic(folder / f'历史-{time.time_ns()}.md', path.read_bytes())
        atomic(path, content.encode('utf-8'))

        audit_doc = {
            'job': job, 'pending': missing, 'chapter_gaps': gaps, 'points': points,
            'formulas': formulas, 'doubts': uncertain, 'aliases': aliases, 'key_pages': key_pages,
            'media': course5.coverage(c, job), 'relations': confirmed, 'connections': cross,
            'clips': [dict(x) for x in clips.values()],
            'reuse_origins': [dict(x) for x in c.execute(
                'select o.n,o.source_job,o.source_unit from reuse_origin o join unit u on u.j=o.j and u.n=o.n '
                'where o.j=? and u.reuse=1 order by o.n', (job,))],
        }
        if is_final:
            course5.remember(c, job, overview, confirmed)
            audit_doc['signature'] = course5.signature(c, job)
        atomic(folder / ('覆盖检查.json' if is_final else '进度检查.json'), packed(audit_doc))
        return {
            'path': str(path), 'pending': missing, 'chapter_gaps': gaps,
            'unique_points': len(points), 'formulas': len(formulas),
            'doubts': len(uncertain), 'key_pages': len(key_pages),
            'final': is_final, 'output_style': style,
        }


def revisit(job: str, first: int, last: int) -> dict:
    """样本有漏项、复用不合适或需纠错时，指定范围升级为原图复核。保留既有草稿。"""
    with db() as c:
        get_unit(c, job, first)
        get_unit(c, job, last)
        if first > last:
            raise ValueError('范围')
        c.execute('delete from chapter where j=? and first<=? and last>=?', (job, last, first))
        for r in c.execute('select * from unit where j=? and n between ? and ?', (job, first, last)).fetchall():
            p = source_path(r)
            if not r['uid']:
                raise ValueError('请先预处理')
            new_route = 'media' if r['route'] == 'media' else ('image' if visual(p) else 'text')
            c.execute(
                "update unit set alias=null,review=1,checked=0,reuse=0,seen=0,picture=0,route=?,why='主动回查' where j=? and n=?",
                (new_route, job, r['n']),
            )
    return full_status(job)


def exposed(func):
    from mcp.server.mcpserver.exceptions import ToolError

    import inspect
    import material_notes
    signature = inspect.signature(func)
    reads = {'library', 'practice', 'search', 'read_pages', 'read_media', 'full_start',
             'full_status', 'full_read', 'local_check', 'page_image', 'original_image',
             'video_frame', 'full_report'}

    @functools.wraps(func)
    def call(*a, **kw):
        try:
            value = func(*a, **kw)
            notes = {}
            if func.__name__ in reads:
                args = signature.bind(*a, **kw).arguments
                notes = material_notes.for_read(func.__name__, args, value)
            if notes or func is read_pages or func.__name__ in ('summary_plan', 'summary_check', 'verify_facts'):
                from mcp.types import CallToolResult, TextContent

                if notes:
                    header = {'user_material_notes': notes}
                    if isinstance(value, Picture):
                        return CallToolResult(content=[
                            TextContent(type='text', text=packed(header).decode('utf-8')),
                            value.to_image_content(),
                        ])
                    value = {**header, **value}
                return CallToolResult(
                    content=[TextContent(type='text', text=packed(value).decode('utf-8'))],
                    structured_content=value,
                )
            return value
        except (ValueError, FileNotFoundError, PermissionError) as exc:
            raise ToolError(str(exc)) from exc

    return call


def guide_save(job: str, body: str, kind: str = '精修讲义', stars: list[str] | None = None) -> dict:
    """保存第二段教学精修稿（精修讲义/结构速查），并自动对照第一段覆盖检查.json核查标星重点、公式、知识点及关键页码锚点是否遗漏。"""
    if policy.check_typesetting(body):
        raise ValueError(policy.FORMULA_GUIDE)
    return audit_guide(job, body, kind, stars, save=True)


def audit_guide(job, body, kind, stars, *, save):
    if kind not in ('精修讲义', '结构速查') or not body.strip():
        raise ValueError('kind 仅限 精修讲义 或 结构速查，且正文不能为空')
    with db() as c:
        manifest(c, job)
    folder = jobs / job
    audit_file = folder / '覆盖检查.json'
    if not audit_file.is_file():
        raise ValueError('请先执行第一段 full_report 生成事实底座与覆盖检查.json')
    audit_data = json.loads(audit_file.read_text('utf-8'))
    facts = validation.fact_audit(body)
    with db() as c:
        if audit_data.get('signature') != course5.signature(c, job):
            raise ValueError('底稿缺少当前签名或已变更，请重新生成最终 full_report')
        for row in c.execute('select * from unit where j=?', (job,)):
            path = source_path(row)
            loc = dict(unit=row['n'], file=row['name'], page=row['page'])
            if not facts.accepts(loc):
                continue
            if row['route'] == 'text':
                info = structure.evidence(c, row['uid']) or extract(path, row['page'], index_db=c)
                if info.get('text') and not info.get('bad'):
                    facts.add(info['text'], dict(loc, basis='page_text'))
                    continue
            # Scanned and media units have no reliable native text. Label the
            # reviewed card explicitly so it cannot be mistaken for raw evidence.
            card = json.loads(row['card']) if row['card'] else {}
            facts.add('\n'.join(card.get('points', [])), dict(loc, basis='card'))
    if audit_data.get('pending') or audit_data.get('chapter_gaps'):
        raise ValueError('第一段事实底座尚有未完成单元或章节缺口，请先补齐')

    check_report = validation.audit_guide(job, body, kind, stars, audit_data, policy, save=save)
    check_report.update(facts.result())
    if save and check_report['fact_conflicts']:
        first = check_report['fact_conflicts'][0]
        raise ValueError(f"讲义第{first['line']}行与单元{first['source']['unit']}冲突，"
                         f"来源为 {first['expected']}，正文为 {first['actual']}")
    path = folder / f'{kind}.md'
    if not save:
        return check_report
    if path.exists():
        atomic(folder / f'历史-{kind}-{time.time_ns()}.md', path.read_bytes())
    atomic(path, body.encode('utf-8'))
    atomic(folder / f'{kind}-核查.json', packed(check_report))
    return {'path': str(path), **check_report}


def load_style() -> dict:
    p = root / 'Background/style_pref.json'
    data = dict(DEFAULT_STYLE)
    if p.is_file():
        try:
            raw = json.loads(p.read_text('utf-8'))
            if isinstance(raw, dict):
                for k in ('mode', 'scope', 'format', 'detail', 'tone', 'custom'):
                    if isinstance(raw.get(k), str):
                        data[k] = raw[k].strip()[:3000 if k=='custom' else 800]
                if isinstance(raw.get('studio'), dict):
                    data['studio'] = raw['studio']
                if isinstance(raw.get('addons'), list):
                    data['addons'] = [str(x).strip() for x in raw['addons'] if str(x).strip()][:32]
        except Exception:
            pass
    return data


def clean_style(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise ValueError('样式配置无效')
    data = dict(DEFAULT_STYLE)
    for k in ('mode', 'scope', 'format', 'detail', 'tone', 'custom'):
        if k in raw:
            data[k] = str(raw[k] or '').strip()[:3000 if k=='custom' else 800]
    if 'addons' in raw:
        if not isinstance(raw['addons'], list):
            raise ValueError('addons 应为数组')
        data['addons'] = [str(x).strip() for x in raw['addons'] if str(x).strip()][:32]
    if isinstance(raw.get('studio'), dict):
        data['studio'] = raw['studio']
    return data


def save_style(raw: dict) -> dict:
    data = clean_style(raw)
    atomic(root / 'Background/style_pref.json', json.dumps(data, ensure_ascii=False, indent=2).encode('utf-8'))
    return data


def get_style() -> dict:
    """读取用户在管理中心保存的全局归纳设置与自定义需求。"""
    return load_style()


def read_pages(target: str, start_page: int = 1, end_page: int = 0, limit_chars: int = 28000, plan_only: bool = False, plan_id: str = '') -> dict:
    """总结先 summary_plan，传 plan_id 记录实际读取页，沿 next_page 读至空，再 summary_check。plan_only=true 仅预检范围，不返回正文、不算已读。轻全量按页区间直读：适用于单章或单份讲义/PPT精讲（约15–250页）。target为Documents内相对文件或子目录路径，返回紧凑正文、零GPU角标重点(badges)、异色强调(colors)及风险候选risk_pages。无level为R0，R1通常跳过，R2先看上下文，R3未解见image_pages。visual_check为历史核图记录，仅复用相同疑点，核新图用save_visual_check。只对正文不能确认的核心公式、图表或纯图内容单轮original_image，不批量核候选；pending_local 须等待本地核验后重读或逐页核图，禁止当作已完成。超长自动返回next_page游标。"""
    return _read_pages(target, start_page, end_page, limit_chars, plan_only, plan_id)


def _read_pages(target, start_page=1, end_page=0, limit_chars=28000, plan_only=False,
                plan_id='', *, selected=None):
    import summary_flow
    return page_reader.read(target, start_page, end_page, limit_chars, plan_only, plan_id,
                            db=db, bulk_cues=bulk_cues, receipts=summary_flow, selected=selected)


def register(app) -> None:
    from study_review import practice
    from summary_flow import summary_plan, summary_check
    from fact_review import verify_facts
    for f in (
        summary_plan, summary_check, verify_facts, library, practice, read_pages, visual_cache.save_visual_check,
        full_start, full_prepare, full_status, full_read, page_image, local_check,
        revisit, full_save, save_batch, chapter_save, full_report, guide_save, get_style,
    ):
        app.tool()(exposed(f))
