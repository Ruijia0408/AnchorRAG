"""Only audited light-reading risks can be reused. Never edits original text."""
from __future__ import annotations

import hashlib
import json
import threading
import time

from source import docs, key

lock = threading.RLock()
seen: dict[tuple[str, int], tuple[str, str]] = {}
opened: dict[tuple[str, int], tuple[str, str]] = {}

RULE = (
    '顺读正文、角标和异色。risk_pages仅候选，优先核image_pages，R2先看上下文，R1通常跳过。'
    '复查和visual_check非原文，仅复用已核疑点，新冲突仍看图。每页最多一次，核后save_visual_check，未解用partial并标页码。'
)


def schema(conn) -> None:
    conn.execute("""
        create table if not exists lite_visual(
            path text, page integer, signature text, ts integer, state text, note text,
            primary key(path, page, signature, ts)
        )
    """)


def observe(conn, path, h: str, pg: int, uid: str, text: str, level: str, hint: str, flags, badges, ink, extra, details, plan: bool) -> dict | None:
    identity = (str(path.resolve()), pg)
    data = ['lite-v1', h, pg, uid, text, level, hint, flags, badges, ink, extra, details]
    sig = hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()
    if not plan:
        with lock:
            if seen.get(identity) != (h, sig):
                opened.pop(identity, None)
            seen[identity] = (h, sig)
    row = conn.execute(
        'select state,note from lite_visual where path=? and page=? and signature=? order by ts desc limit 1',
        (*identity, sig),
    ).fetchone()
    if row and row[0] != 'revoke':
        return {'state': row[0], 'note': row[1]}
    return None


def viewed(path, page: int, h: str) -> None:
    k = (str(path.resolve()), page)
    with lock:
        pair = seen.get(k)
        if pair and pair[0] == h and key(path) == h:
            opened[k] = pair


def save_visual_check(file: str, page: int, note: str, state: str = 'partial') -> dict:
    """仅轻量直读，先read_pages再original_image。file为相对文件，page为文件页。note注明核对位置、原图所见和差异，不能只填已读。仅全页风险已逐一核实传resolved，未解或仅部分用partial。撤销传revoke和理由。"""
    from functools import partial
    from course_store import db
    from dbcore import DB_PATH
    from pages3 import bulk_cues
    import page_reader

    connection = partial(db, DB_PATH)

    p = (docs / file).resolve()
    if not p.is_relative_to(docs.resolve()) or not p.is_file() or page < 1:
        raise ValueError('文件或页码无效')
    note = note.strip()
    if state not in ('resolved', 'partial', 'revoke') or not 8 <= len(note) <= 420:
        raise ValueError('状态无效或缺少具体核图依据（8–420字）')
    k = (str(p), page)
    with lock:
        prior = seen.get(k)
        receipt = opened.get(k)
    if not prior or (state != 'revoke' and prior != receipt):
        raise ValueError('请在本服务先直读该页并查看原图')

    now = page_reader.read(file, page, page, db=connection, bulk_cues=bulk_cues)['pages']
    with lock:
        if not now or not now[0].get('level') or prior != seen.get(k) or prior[0] != key(p):
            raise ValueError('证据变化，请重新核图')
        with connection() as conn:
            schema(conn)
            conn.execute('insert into lite_visual values(?,?,?,?,?,?)', (*k, prior[1], time.time_ns(), state, note))
        opened.pop(k, None)
    return {'page': page, 'state': state}
