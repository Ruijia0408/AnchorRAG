"""Local evidence, page relations and searchable visual outlines. No network except local llama."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import re
import time
import zlib
from pathlib import Path

from dbcore import DB_PATH, DATA as ROOT, open_db, table_exists
import source

DB = DB_PATH
VERSION = 'qwen3.5-4b/outline-v1'

_RE_LINE = re.compile(r'^(\s*)(?:[-*•+]\s+)?(.+?)\s*$')
_RE_NON_ALNUM = re.compile(r'[\W_]+')


def schema(conn) -> None:
    conn.executescript("""
    create table if not exists vec(id text primary key,body text,v blob);
    create table if not exists origin(path text,h text,page integer,part integer,id text,uid text,primary key(path,page,part));
    create index if not exists origin_id on origin(id);
    create table if not exists stamp(path text primary key,h text,warn text);
    create index if not exists stamp_digest on stamp(h);
    create table if not exists evidence(uid text primary key, data blob not null);
    create table if not exists source_page(path text,h text,page integer,uid text,visual int,primary key(path,page));
    create index if not exists source_uid on source_page(uid);
    create table if not exists outline(uid text primary key,model text,state text,reason text,updated int);
    create table if not exists node(uid text,n integer,parent integer,label text,primary key(uid,n));
    create table if not exists branch(uid text,part int,id text,primary key(uid,part));
    create index if not exists branch_id on branch(id);
    """)
    import index_state
    index_state.install(conn)


def remember(conn, path: Path, h: str, page: int, obj: dict) -> None:
    uid = obj['uid']
    # An edited document often reuses most of its existing page UIDs.
    if not conn.execute('select 1 from evidence where uid=?', (uid,)).fetchone():
        data = zlib.compress(json.dumps(obj, ensure_ascii=False, separators=(',', ':')).encode('utf-8'), 6)
        conn.execute('insert or ignore into evidence values(?,?)', (uid, data))
    vis = int(obj['visual'] and (obj['mixed'] or obj['bad'] or obj['draw'] or not obj['native'].strip()))
    conn.execute('insert or replace into source_page values(?,?,?,?,?)', (str(path), h, page, uid, vis))


def evidence(conn, uid: str) -> dict | None:
    row = conn.execute('select data from evidence where uid=?', (uid,)).fetchone()
    return json.loads(zlib.decompress(row[0])) if row else None


def lookup(path: Path, h: str, page: int) -> dict | None:
    if not DB.is_file():
        return None
    with open_db(DB, readonly=True, timeout=4.0) as conn:
        if not table_exists(conn, 'source_page'):
            return None
        row = conn.execute(
            'select uid from source_page where path=? and h=? and page=?',
            (str(path), h, page),
        ).fetchone()
        return evidence(conn, row[0]) if row else None


def stats(conn) -> dict:
    if not table_exists(conn, 'source_page'):
        return {'total': 0, 'done': 0, 'pending': 0, 'failed': 0, 'risk': 0, 'verified': 0}
    total, done, failed, risk, verified = conn.execute("""
        select count(*),
               count(case when state in ('candidate','verified') then 1 end),
               count(case when state='failed' then 1 end),
               count(case when state='candidate' and reason!='' then 1 end),
               count(case when state='verified' then 1 end)
        from source_page left join outline using(uid) where visual=1
    """).fetchone()

    reviewed = verified
    breakdown: dict[str, int] = {}
    if table_exists(conn, 'second_pass'):
        checked, risk = conn.execute("""
            select count(case when s.state in ('match','risk') then 1 end),
                   count(case when s.state in ('risk','failed') then 1 end)
            from source_page p join outline o using(uid)
            left join second_pass s on s.uid=p.uid and s.version=o.updated
            where p.visual=1 and o.state='candidate'
        """).fetchone()
        breakdown = dict(conn.execute("""
            select case
                when s.state='deferred' or (s.model='large-pdf-skip' and s.state='match') then 'deferred'
                when s.state='failed' then 'failed'
                when s.state!='match' then 'risk'
                when s.model='native-check' then 'native'
                when s.model='fast-pass' then 'rules'
                else 'vision' end, count(*)
            from source_page p join outline o using(uid)
            join second_pass s on p.uid=s.uid and s.version=o.updated
            where p.visual=1 and o.state='candidate' group by 1
        """))
        reviewed = verified + sum(v for k, v in breakdown.items() if k not in ('deferred', 'failed'))

    colored = marked = uncertain = 0
    if table_exists(conn, 'ink'):
        colored, marked, uncertain = conn.execute("""
            select count(*),
                   count(case when i.spans!='[]' then 1 end),
                   count(case when i.state='uncertain' then 1 end)
            from source_page p join outline o using(uid)
            join ink i on i.uid=p.uid and i.version=o.updated where p.visual=1
        """).fetchone()

    audit_failed = breakdown.get('failed', 0)
    awaiting_review = max(0, done - reviewed - audit_failed)
    return {
        'total': total,
        'done': done,
        'pending': max(0, total - done - failed),
        'failed': failed,
        'risk': risk,
        'verified': verified,
        'checks': breakdown,
        'reviewed': reviewed,
        'awaiting_review': awaiting_review,
        'colors': colored,
        'marked': marked,
        'uncertain': uncertain,
    }


def parse(text: str) -> tuple[list[tuple[int, int, str]], list[str]]:
    """Parse the model's indented list without inventing missing nodes."""
    nodes: list[tuple[int, int, str]] = []
    stack: list[tuple[int, int]] = []
    issues: list[str] = []
    if not text or len(text) > 24000:
        raise ValueError('没有有效的结构输出')
    for line in text.expandtabs(2).splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith(('~~~', '```')):
            continue
        m = _RE_LINE.match(line)
        indent = len(m[1])
        label = m[2].strip()
        if label in ('[无正文]', '[不清]', 'UNCERTAIN') and len(text.strip()) < 20:
            raise ValueError('本地模型未读出正文')
        if '[不清]' in label or '[无正文]' in label:
            issues.append('存在缺字')
        if indent % 2:
            issues.append('层级缩进异常')
        while stack and stack[-1][0] >= indent:
            stack.pop()
        if not stack and indent:
            issues.append('层级跳跃')
            indent = 0
        elif stack and indent - stack[-1][0] > 2:
            issues.append('层级跳跃')
            indent = stack[-1][0] + 2
        n = len(nodes) + 1
        if n > 1500 or len(stack) > 48:
            raise ValueError('结构层级异常')
        nodes.append((n, stack[-1][1] if stack else 0, label))
        stack.append((indent, n))
    if not nodes:
        raise ValueError('没有可读取的节点')
    return nodes, issues


def render(nodes) -> str:
    levels = {0: -1}
    out = []
    for n, parent, label in nodes:
        levels[n] = levels[parent] + 1
        out.append('  ' * levels[n] + '- ' + label)
    return '\n'.join(out)


def chunks(nodes):
    parents = {p for _, p, _ in nodes}
    paths = {0: ''}
    block = ''
    for n, p, t in nodes:
        paths[n] = (f'{paths[p]} → ' if p else '') + t
        if n in parents:
            continue
        path = paths[n]
        if block and len(block) + len(path) > 490:
            yield block
            block = ''
        while len(path) > 490:
            yield path[:490]
            path = path[420:]
        block = f'{block}\n{path}'.strip()
    if block:
        yield block


def check(nodes, obj, issues: list[str]) -> str:
    body = ''.join(_RE_NON_ALNUM.sub('', x[2]).lower() for x in nodes)
    if not body:
        raise ValueError('空白或无法辨认')
    return '、'.join(dict.fromkeys(issues)) or '待千问独立复查'


def details(conn, uid: str) -> dict | None:
    if not table_exists(conn, 'outline'):
        return None
    r = conn.execute('select state,reason,model,updated from outline where uid=?', (uid,)).fetchone()
    if not r:
        return None
    nodes = conn.execute('select n,parent,label from node where uid=? order by n', (uid,)).fetchall()
    return {
        'state': r[0],
        'reason': r[1],
        'model': r[2],
        'version': r[3],
        'body': render(nodes),
        'count': len(nodes),
    }


def get_details(path: Path, h: str, page: int) -> dict | None:
    if not DB.exists():
        return None
    with open_db(DB, readonly=True, timeout=4.0) as conn:
        if not table_exists(conn, 'source_page'):
            return None
        r = conn.execute(
            'select uid,visual from source_page where path=? and h=? and page=?',
            (str(path), h, page),
        ).fetchone()
        if not r or not r[1]:
            return None
        import policy
        import rounds

        uid = r[0]
        body = details(conn, uid) or {'state': 'pending'}
        audit = rounds.audit(conn, uid)
        if 'version' in body:
            body['ink'] = rounds.colors(conn, uid, body['version'])
        if body['state'] == 'candidate' and audit:
            body['audit'] = audit['state']
            if audit['state'] == 'risk':
                body['diff'] = rounds.difference(conn, uid, body)
            if not conn.execute('select 1 from evidence where uid=?', (uid,)).fetchone():
                body.update(audit='deferred', reason='页面证据缺失，请重新索引', basis='待补充索引')
                return body
            dec = policy.lookup(conn, path, page)
            body['reason'] = dec['reason'] or dec['basis']
            body['basis'] = dec['basis']
            body['audit'] = {'local': 'deferred', 'image': 'risk', 'text': 'match'}[dec['action']]
        return body


def assert_current(conn, path: Path, h: str, page: int, uid: str) -> None:
    if (
        not path.resolve().is_relative_to(source.docs.resolve())
        or not path.is_file()
        or source.key(path) != h
        or not conn.execute(
            'select 1 from source_page where path=? and h=? and page=? and uid=?',
            (str(path), h, page, uid),
        ).fetchone()
    ):
        raise ValueError('原件或索引已变化，请刷新后重新处理')


def store(conn, path: Path, h: str, page: int, uid: str, body: str, vector_fn, guard, verified: str = '', expected=None, model: str = VERSION) -> None:
    assert_current(conn, path, h, page, uid)
    obj = evidence(conn, uid)
    prev_row = conn.execute('select model from outline where uid=?', (uid,)).fetchone()
    previous_model = prev_row[0] if prev_row else None
    nodes, issues = parse(body)
    if verified and issues:
        raise ValueError('请检查层级或未解决的标记。每层缩进两个空格。')
    reason = check(nodes, obj, issues)
    from pages3 import FlatOutline, SplitOutline
    if isinstance(body, FlatOutline):
        reason = '平铺转录，请核对图形关系、上下标和表格列对应'
    if isinstance(body, SplitOutline):
        reason = '分区转录，边界可能重复或截断，请核对整页'

    vectors = []
    for part, text in enumerate(chunks(nodes), 1):
        idx = hashlib.sha256(text.encode('utf-8')).hexdigest()
        guard()
        old = conn.execute('select 1 from vec where id=?', (idx,)).fetchone()
        vec = None if old else vector_fn(text).tobytes()
        vectors.append((part, idx, text, vec))
    guard()

    with conn:
        conn.execute('begin immediate')
        assert_current(conn, path, h, page, uid)
        current = conn.execute('select state,updated from outline where uid=?', (uid,)).fetchone()
        if verified:
            if not current or current[1] != expected:
                raise ValueError('结构已更新，请重新打开核对')
        elif current and current[0] == 'verified':
            return
        conn.execute('delete from node where uid=?', (uid,))
        conn.execute('delete from branch where uid=?', (uid,))
        chosen_model = previous_model if verified and previous_model else model
        conn.execute(
            'insert or replace into outline values(?,?,?,?,?)',
            (uid, chosen_model, 'verified' if verified else 'candidate', verified or reason, time.time_ns() // 1000),
        )
        conn.executemany('insert into node values(?,?,?,?)', [(uid, *row) for row in nodes])
        for part, idx, text, vec in vectors:
            if vec is not None:
                conn.execute('insert or ignore into vec values(?,?,?)', (idx, text, vec))
            if not conn.execute('select 1 from vec where id=?', (idx,)).fetchone():
                raise ValueError('向量已变动，请重试')
            conn.execute('insert into branch values(?,?,?)', (uid, part, idx))
        if verified:
            prune(conn)
            (ROOT / 'Background/complete.json').unlink(missing_ok=True)


@contextmanager
def retire_replaced(conn, path, scoped):
    """Within the publishing transaction, prune only superseded, unreferenced content."""
    if not scoped:
        yield
        return
    old_pages = {r[0] for r in conn.execute('select uid from source_page where path=?', (path,))}
    old_chunks = {r[0] for r in conn.execute('select id from origin where path=?', (path,))}
    yield
    if old_pages:
        has_units = table_exists(conn, 'unit')
        for uid in old_pages:
            if conn.execute('select 1 from source_page where uid=? limit 1', (uid,)).fetchone():
                continue
            if has_units and conn.execute('select 1 from unit where uid=? limit 1', (uid,)).fetchone():
                continue
            old_chunks.update(r[0] for r in conn.execute('select id from branch where uid=?', (uid,)))
            for table in ('node', 'branch', 'outline', 'evidence'):
                conn.execute(f'delete from {table} where uid=?', (uid,))
    conn.executemany(
        'delete from vec where id=? and not exists(select 1 from origin where origin.id=vec.id) '
        'and not exists(select 1 from branch where branch.id=vec.id)',
        ((key,) for key in old_chunks))


def prune(conn) -> None:
    conn.execute(
        'delete from vec where not exists(select 1 from origin where origin.id=vec.id) '
        'and not exists(select 1 from branch where branch.id=vec.id)'
    )


def review(path: Path, h: str, page: int, body: str, version: int) -> dict | None:
    import retrieval_runtime

    with open_db(DB, timeout=20.0) as conn:
        r = conn.execute(
            'select uid from source_page where path=? and h=? and page=?',
            (str(path), h, page),
        ).fetchone()
        if not r:
            raise ValueError('请先更新索引')
        store(conn, path, h, page, r[0], body, retrieval_runtime.vector, lambda: None, '管理中心对照原图确认', version)
        return details(conn, r[0])


def run(conn, gate, vector_fn, retry: bool = False) -> list[str]:
    from localvision import default_model

    if default_model() == 'off':
        return []
    from pages3 import Batch, first_pass

    todo = conn.execute("""
        select path,h,page,source_page.uid,state from source_page left join outline using(uid)
        where visual=1 and (state is null or (state='failed' and
            (? or (model not like '%/v8' and (reason like '%长度上限%' or reason='结构层级异常' or reason like '%超时%')))))
        group by source_page.uid order by state='failed' desc,path,page
    """, (int(retry),)).fetchall()
    warnings: list[str] = []
    if not todo:
        return warnings

    total = len(todo)
    with Batch() as batch:
        for i, (path_str, h, page, uid, state) in enumerate(todo, 1):
            p = Path(path_str)

            def guard():
                if hasattr(gate, 'checkpoint'):
                    gate.checkpoint()
                elif gate:
                    gate(p, i, total, page)

            try:
                if gate:
                    gate(p, i, total, page)
                guard()
                assert_current(conn, p, h, page, uid)
                body = first_pass(p, page, uid, batch, guard, recovery=state=='failed')
                if not body:
                    raise ValueError('；'.join(batch.errors) or '千问未返回内容')
                store(conn, p, h, page, uid, body, vector_fn, guard, model=f'Qwen3.5-{batch.model}/v8')
                if hasattr(gate, 'between_pages'):
                    gate.between_pages()
            except InterruptedError:
                raise
            except Exception as exc:
                message = str(exc)[:180]
                warnings.append(f'{p.name} 第{page}页 {message}')
                if batch.errors:
                    lower = message.lower()
                    if '长度上限' not in message and '400' not in message and 'timed out' not in lower:
                        raise RuntimeError(f'千问暂不可用，已保留原件和断点。{message}') from exc
                    if 'timed out' in lower:
                        batch.reset_server()
                        message = '单页提取超时，保留整页供核对'
                    batch.failed.discard('qwen')
                    batch.errors.clear()
                with conn:
                    conn.execute(
                        "insert into outline values(?,?,?,?,?) on conflict(uid) do update set "
                        "model=excluded.model,state=excluded.state,reason=excluded.reason,updated=excluded.updated "
                        "where outline.state='failed'",
                        (uid, f'Qwen3.5-{batch.model}/v8', 'failed', message, time.time_ns() // 1000),
                    )
    return warnings


def search(conn, q: str, limit: int, embedding, terms_fn, rerank, allowed=lambda _: True, prime=None, scope_key=None, locations=None) -> list[dict]:
    """Rank semantic paths separately so model text never passes as native text."""
    import numpy as np
    import phrase_rank
    import retrieval_runtime
    import rounds

    conn.create_function('in_scope', 1, allowed)
    sql = (
        'select id,body,v from vec where exists('
        'select 1 from branch b join source_page sp on b.uid=sp.uid '
        'where b.id=vec.id and in_scope(sp.path))'
    )
    rows, matrix, bm25 = retrieval_runtime.cached_corpus(conn, 'branch', scope_key, sql)
    if not rows:
        return []
    dense = matrix @ embedding()
    lex = bm25.get_scores(terms_fn(q))
    mixed = dense + 0.20 * lex / max(1e-8, float(np.max(lex)))
    order = np.argsort(-mixed)
    exact = phrase_rank.literal_indices(q, rows)
    if locations is not None:
        locations.extend(phrase_rank.locations(conn, rows, exact, 'branch', source.docs, source.key))
    candidates = phrase_rank.include(order, [k for k in order[:8] if lex[k] > 0 or dense[k] > 0.52], exact)

    out: list[dict] = []
    seen: set[str] = set()
    if prime and candidates:
        prime([rows[k][1] for k in candidates])
    ranked = sorted(candidates, key=lambda idx: rerank(rows[idx][1]), reverse=True)
    for k in phrase_rank.prioritize(ranked, exact):
        idx, text, _ = rows[k]
        if rerank(text) < -4 and k not in exact:
            continue
        query_rows = conn.execute("""
            select path,h,page,b.uid,state,reason
            from branch b join source_page using(uid) join outline using(uid)
            where b.id=? and in_scope(path) order by state='verified' desc,path
        """, (idx,))
        primary = None
        for path_str, h, page, uid, state, reason in query_rows:
            if uid in seen:
                continue
            p = Path(path_str)
            try:
                assert_current(conn, p, h, page, uid)
            except (ValueError, OSError):
                continue
            if primary is not None:
                primary['same_text_sources'].append({'file': str(p.relative_to(source.docs)), 'page': page})
                if len(primary['same_text_sources']) >= 8:
                    break
                continue
            lines = text.splitlines()
            paths = [line for line in lines if ' → ' in line]
            if len(paths) == len(lines) and len(paths) > 1:
                groups: dict[str, list[str]] = {}
                for path_text in paths:
                    head, leaf = path_text.rsplit(' → ', 1)
                    groups.setdefault(head, []).append(leaf)
                text = '\n'.join(f'{a} → {"、".join(b)}' for a, b in groups.items())
            if state == 'candidate':
                rec = rounds.audit(conn, uid)
                if rec:
                    reason = rec['reason'] or '两轮一致，未经人工确认'
            entry = {
                'file': str(p.relative_to(source.docs)),
                'page': page,
                'structure': text,
                'verified': state == 'verified',
                'note': reason,
            }
            marks = rounds.tags(conn, uid, details(conn, uid))
            if marks:
                entry['color_emphasis'] = marks
            entry['same_text_sources'] = []
            primary = entry
            out.append(entry)
            seen.add(uid)
        if len(out) >= min(3, limit):
            break
    return out
