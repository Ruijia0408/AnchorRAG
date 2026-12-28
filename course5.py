"""Whole-course media evidence, compact cross-chapter indexes and report cache."""
from __future__ import annotations

import collections
import json
import time
import unicodedata
from pathlib import Path

from dbcore import pack_json, sha256_bytes
import catalog
import source
import speech
import video3


def digest(x) -> str:
    return sha256_bytes(pack_json(x))


def schema(c) -> None:
    c.executescript("""
    create table if not exists course_clip(j text,n integer,a integer,b integer,events integer,frames integer,risks text,primary key(j,n));
    create table if not exists course_final(j text primary key,signature text,overview text,created integer);
    create table if not exists course_relations(j text,signature text,body text,primary key(j,signature));
    create table if not exists course_final_history(j text,signature text,overview text,created integer);
    """)


def files(scope: str) -> list[Path]:
    target = (source.docs / scope).resolve()
    if not target.is_relative_to(source.docs.resolve()):
        raise ValueError('超出资料目录')
    if not target.exists():
        return []
    paths = target.rglob('*') if target.is_dir() else [target]
    return sorted(
        [
            catalog.safe(p)
            for p in paths
            if p.suffix.lower() in catalog.MEDIA
            and p.is_file()
            and not p.name.startswith('~$')
            and catalog.course(p).casefold() != catalog.INBOX.casefold()
        ],
        key=source.natural,
    )


def plan(c, p: Path) -> list[dict]:
    meta = c.execute("""
        select i.h,i.mtime,i.bytes,m.state,l.job,l.side,l.detail,j.duration,m.kind,j.model,j.source
        from media_info i join media_slot m using(path)
        join speech_link l on i.path=l.path and i.h=l.h
        join speech_job j on j.job=l.job where i.path=?
    """, (str(p),)).fetchone()
    if not meta or meta[3] not in ('done', 'risk', 'silent'):
        raise ValueError('本地转写尚未完成')
    h, mtime, size, state, voice, side, detail, duration, kind, model, origin = meta
    if speech.stamp(p) != (mtime, size, side) or source.key(p) != h:
        raise ValueError('原件或字幕已变化')

    events = [tuple(x) for x in c.execute('select a,b,src,raw,clean,flag,attempts from speech_part where job=? order by a,b,src', (voice,))]
    if '音轨 ' in origin:
        covered = 0
        for a, b, *_ in events:
            if a - covered >= 350:
                raise ValueError('本地音轨记录存在未处理区间')
            covered = max(covered, b)
        if duration - covered >= 350:
            raise ValueError('本地音轨末尾缺少记录')

    if kind == '视频':
        v = video3.status(c, h)
        if v['state'] not in ('done', 'risk') or not v['frames'] or v['read'] != v['frames']:
            raise ValueError('关键帧尚未全部识别')
        duration = max(duration, v['duration_ms'])
        frames = [tuple(x) for x in c.execute("""
            select e.t,e.t,'frame',f.body,f.body,f.flag,e.reason from video_event e
            join video_pick k using(job,t) join video_fact f on f.frame=e.frame and f.version=?
            where e.job=? order by e.t
        """, (video3.VERSION, video3.key(h)))]
        if len(frames) != v['frames']:
            raise ValueError('关键帧记录不完整')
        events.extend(frames)
        events.sort(key=lambda r: r[:3])

    if not events:
        events = [(0, duration, 'asr', '', '', '没有可用的本地转录', '[]')]

    import video_align

    links = video_align.resolve(c, events, voice=voice) if kind == '视频' else {}
    chunks = []
    part = []
    cost = 0
    for row in events:
        weight = len(row[4]) + 24
        if part and (cost + weight > 7200 or len(part) >= 120 or row[0] - part[0][0] >= 180000):
            chunks.append(part)
            part = []
            cost = 0
        part.append(row)
        cost += weight
    chunks.append(part)

    result = []
    for i, rows in enumerate(chunks):
        a = rows[0][0] if i else 0
        b = max(max(x[1] for x in rows), chunks[i + 1][0][0] if i + 1 < len(chunks) else duration)
        flags = [f'{video3.label(x[0])} {x[5]}' for x in rows if x[5]]
        if i == 0 and detail:
            flags.insert(0, detail)
        uid = digest(['clip-v5', h, model, origin, video3.VERSION if kind == '视频' else None, a, b, rows, flags])
        result.append({'uid': uid, 'a': a, 'b': b, 'rows': rows, 'flags': flags, 'links': links})
    return result


def build(c, scope: str, docs_list: list[Path]):
    paths = files(scope)
    if not paths:
        return [], {}, []
    if (source.docs / scope).resolve() == source.docs.resolve() and len({catalog.course(p) for p in docs_list + paths}) > 1:
        raise ValueError('为避免跨课程混用，请指定一个课程目录')
    blocks = {}
    wait = []
    rows = []
    for p in paths:
        name = str(p.relative_to(source.docs))
        try:
            clips = plan(c, p)
        except (ValueError, OSError) as exc:
            wait.append({'file': name, 'why': str(exc)})
            continue
        h = source.key(p)
        for i, cl in enumerate(clips, 1):
            rows.append((name, h, i))
            blocks[name, i] = cl
    return rows, blocks, wait


def attach(c, j: str, goal: str, mode: str, scope: str, rows, blocks) -> None:
    for n, (name, h, i) in enumerate(rows, 1):
        if (name, i) not in blocks:
            continue
        x = blocks[name, i]
        uid = x['uid']
        risk = '；'.join(x['flags'])
        around = [blocks.get((name, k), {}).get('uid') for k in (i - 1, i + 1)]
        context = digest([scope, goal, mode, name, uid, around])
        card = None
        if mode == 'balanced' and not risk:
            prior = c.execute(
                "select card from unit where j<>? and route='media' and ph=? and uid=? and checked=1 and card is not null order by rowid desc limit 1",
                (j, context, uid),
            ).fetchone()
            if prior:
                prev = json.loads(prior[0])
                if prev.get('portable') and not prev.get('doubts'):
                    card = prior[0]
        c.execute(
            "update unit set route='media',uid=?,ph=?,why=?,review=?,checked=?,card=?,reuse=? where j=? and n=? and uid is null",
            (uid, context, risk, int(bool(risk) or mode == 'strict'), int(bool(card)), card, int(bool(card)), j, n),
        )
        c.execute(
            'insert or ignore into course_clip values(?,?,?,?,?,?,?)',
            (j, n, x['a'], x['b'], len(x['rows']), sum(r[2] == 'frame' for r in x['rows']), risk),
        )


def clip(c, r, cache: dict) -> dict:
    name = r['name']
    if name not in cache:
        cache[name] = plan(c, catalog.safe(source.docs / name))
    data = cache[name]
    if r['page'] > len(data) or data[r['page'] - 1]['uid'] != r['uid']:
        raise ValueError('音画证据已更新，需重新 full_start，原任务保留')
    return data[r['page'] - 1]


def interval(x) -> str:
    return f"{video3.label(x['a'])}–{video3.label(x['b'])}"


def media_item(c, r, x: dict, stage: str) -> dict:
    item: dict = {'unit': r['n'], 'file': r['name'], 'time': interval(x), 'events': len(x['rows'])}
    if x['flags']:
        item['warnings'] = x['flags']
    card = json.loads(r['card']) if r['card'] else None
    if stage in ('outline', 'cards'):
        item['topics'] = card['points'] if card else []
        if card:
            item.update(chapter=card['chapter'], links=card['links'], doubts=card['doubts'])
            if stage == 'cards':
                item['card'] = card
            elif r['reuse']:
                item['cached'] = card['note']
    else:
        if stage == 'source':
            item['segments'] = [
                {'start_ms': a, 'end_ms': b, 'source': src, 'text': t, 'flag': f, 'attempts': json.loads(extra) if src == 'asr' else []}
                for a, b, src, t, _, f, extra in x['rows']
            ]
            video3.annotate_raw(item)
        else:
            import video_align

            item.update(video3.pack(video3.render_rows(x['rows'], {})))
            video_align.attach(item, x['links'], x['rows'])
            c.execute('update unit set seen=? where j=? and n=?', (2 if stage == 'review' else 1, r['j'], r['n']))
        if card:
            item['saved'] = card
    return item


def validate(c, j) -> None:
    name = j['id']
    old = c.execute('select name,h,page,uid from unit where j=? order by n', (name,)).fetchall()
    media = [r for r in old if Path(r['name']).suffix.lower() in catalog.MEDIA]
    current = files(j['scope'])
    if {r['name'] for r in media} != {str(p.relative_to(source.docs)) for p in current}:
        raise ValueError('音视频清单已变化，需重新 full_start')
    originals = {r['name']: r['h'] for r in old}
    scope = (source.docs / j['scope']).resolve()
    names = {str(p.relative_to(source.docs)) for p in source.files() if p == scope or p.is_relative_to(scope)}
    if names != {n for n in originals if Path(n).suffix.lower() not in catalog.MEDIA}:
        raise ValueError('课程文档清单已变化，需重新 full_start')
    for n, h in originals.items():
        if source.key(source.docs / n) != h:
            raise ValueError('课程文件已更新，需重新 full_start')
    for p in current:
        rel_name = str(p.relative_to(source.docs))
        if [r['uid'] for r in media if r['name'] == rel_name] != [x['uid'] for x in plan(c, p)]:
            raise ValueError('时间轴已变化，需重新 full_start')


def coverage(c, j: str) -> dict:
    row = c.execute('select count(*),sum(events),sum(frames),sum(risks!="") from course_clip where j=?', (j,)).fetchone()
    if not row[0]:
        return {}
    return {'clips': row[0], 'events': row[1], 'frames': row[2], 'flagged_clips': row[3]}


def signature(c, j: str) -> str:
    return digest([
        [tuple(x) for x in c.execute(sql, (j,))]
        for sql in (
            'select n,uid,alias,card,checked,review,route from unit where j=? order by n',
            'select first,last,title,body from chapter where j=? order by first',
        )
    ])


def relation_data(c, j: str, data) -> list[dict]:
    if data is None:
        r = c.execute('select body from course_relations where j=? and signature=?', (j, signature(c, j))).fetchone()
        return json.loads(r[0]) if r else []
    if not isinstance(data, list):
        raise ValueError('关联须为列表')
    refs = {}
    for x in c.execute('select u.n,u.name,u.page,u.alias,u.card,k.a,k.b from unit u left join course_clip k using(j,n) where u.j=?', (j,)):
        if not x['card'] and not x['alias']:
            continue
        refs[x['n']] = f"{x['name']} · {interval(x) if x['a'] is not None else '页或段 ' + str(x['page'])}"
    result = []
    for x in data:
        if not isinstance(x, dict) or not isinstance(x.get('units'), list) or not isinstance(x.get('claim'), str) or not x['claim'].strip():
            raise ValueError('每项须有 claim 和 units')
        if not all(type(n) is int and n in refs for n in x['units']) or len(set(x['units'])) < 2:
            raise ValueError('每条关联至少需要两个不同且已分析的有效单元')
        ns = list(dict.fromkeys(x['units']))
        result.append({'claim': x['claim'].strip(), 'units': ns, 'sources': [refs[n] for n in ns]})
    return result


def remember(c, j: str, overview: str, relations: list[dict]) -> None:
    sig = signature(c, j)
    c.execute('insert or replace into course_relations values(?,?,?)', (j, sig, json.dumps(relations, ensure_ascii=False)))
    prev = c.execute('select * from course_final where j=?', (j,)).fetchone()
    if prev:
        c.execute('insert into course_final_history values(?,?,?,?)', tuple(prev))
    c.execute('insert or replace into course_final values(?,?,?,?)', (j, sig, overview, int(time.time())))


def connections(c, j: str) -> list[dict]:
    idx: dict[str, dict] = collections.defaultdict(dict)
    labels = {}
    for a, b, title in c.execute('select first,last,title from chapter where j=?', (j,)):
        for n in range(a, b + 1):
            labels[n] = (a, title)
    mentions = []
    concepts: set[str] = set()
    for row in c.execute('select n,name,card from unit where j=? and card is not null order by n', (j,)):
        card = json.loads(row['card'])
        context = (row['name'], card.get('chapter', ''), labels.get(row['n']))
        concepts.update(unicodedata.normalize('NFC', x.strip()) for x in card.get('links', []) if 2 <= len(x.strip()) <= 48)
        mentions.append((row['n'], context, unicodedata.normalize('NFC', '\n'.join([card['note'], *card['points'], *card.get('formulas', [])]))))
        for field in ('links', 'formulas', 'points'):
            for term in card.get(field, []):
                k = unicodedata.normalize('NFC', term.strip())
                if len(k) >= 2:
                    idx[k][row['n']] = context
    if concepts:
        by_first = collections.defaultdict(list)
        for t in sorted(concepts):
            by_first[t[0]].append(t)
        for n, context, text in mentions:
            for ch in set(text).intersection(by_first):
                for term in by_first[ch]:
                    if term in text:
                        idx[term][n] = context
    results = []
    for term, units in idx.items():
        contexts = len(set(units.values()))
        if contexts > 1:
            results.append({'term': term, 'units': sorted(units), 'contexts': contexts})
    return sorted(results, key=lambda item: (-item['contexts'], -len(item['units']), item['term']))


def brief(c, m, start: int, amount: int, stage: str) -> dict:
    j = m['id']
    validate(c, m)
    if stage == 'connections':
        data = [{'type': '归纳关联', **x} for x in relation_data(c, j, None)] + [{'type': '共同术语候选', **x} for x in connections(c, j)]
    else:
        data = [{'first': r['first'], 'last': r['last'], 'title': r['title'], 'body': r['body']} for r in c.execute('select * from chapter where j=? order by first', (j,))]
    page = []
    size = 0
    cap = min(32, max(1, amount))
    for row in data[start - 1:]:
        if page and (size >= 9000 or len(page) >= cap):
            break
        page.append(row)
        size += len(str(row))
    n = start + len(page)
    out: dict = {'items': page, 'total': len(data), 'next': n if n <= len(data) else None}
    if stage == 'brief':
        old = c.execute('select signature,overview from course_final where j=?', (j,)).fetchone()
        out['current'] = bool(old and old[0] == signature(c, j))
        if out['current'] and start == 1:
            out['overview'] = old[1]
            out['saved_relations'] = len(relation_data(c, j, None))
        out['pending_review'] = [r[0] for r in c.execute('select n from unit where j=? and review=1 and checked=0 order by n limit 12', (j,))]
        out['doubt_units'] = [r[0] for r in c.execute("select n from unit where j=? and (json_extract(card,'$.doubts')!='' or (route='media' and why!='')) order by n", (j,))]
        out['media'] = coverage(c, j)
    return out
