"""Local course boundaries, reversible intake and virtual classification."""
from __future__ import annotations

import contextlib
import json
import os
import re
import sqlite3
import subprocess
import threading
import time
from collections import Counter
from pathlib import Path

from dbcore import DB_PATH, connect, table_exists
import media_v1
import source
from source import docs, key, root
import media_store
from media_timeline import SIDE

DB = DB_PATH
INBOX = '00_自动归类'
MEDIA = media_v1.MEDIA
TYPES = ['课堂课件', '教材', '课堂笔记', '习题与作业', '历年试卷', '参考文献', '实验资料', '项目资料', '其他']
VOCAB = {
    '思想道德与法治': ['思想道德', '思政', '凝道成德', '社会主义核心价值观', '人生观', '道德规范', '法治思维'],
    '高等数学': ['高等数学', '高数', '微积分', '不定积分', '定积分', '换元积分', '积分换元', '极限', '导数', '泰勒公式', '拉格朗日中值定理'],
    '电路分析': ['电路分析', '电路原理', '基尔霍夫', '戴维宁', '一阶电路', '节点电压法', '电路定理', '网孔电流'],
    '线性代数': ['线性代数', '矩阵', '行列式', '特征向量', '线性方程组'],
    '大学物理': ['大学物理', '牛顿运动', '角动量', '刚体', '电磁感应', '机械振动'],
    '大学英语': ['大学英语', 'college english', '英语听力'],
}
LOCK = threading.RLock()

_RE_BAD_PART = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RE_WS = re.compile(r'\s+')
_RE_CHAPTER = re.compile(r'第[一二三四五六七八九十百\d]+[章篇讲单元专题]{1,2}[^\r\n。]{0,22}')
_KIND_RULES = [
    ('历年试卷', re.compile(r'真题|试卷|期末考试', re.I)),
    ('习题与作业', re.compile(r'习题|作业|课后题|练习册', re.I)),
    ('课堂笔记', re.compile(r'笔记|手写', re.I)),
    ('实验资料', re.compile(r'实验|测量报告', re.I)),
    ('参考文献', re.compile(r'论文|文献|journal', re.I)),
    ('教材', re.compile(r'教材|课本|教科书', re.I)),
    ('项目资料', re.compile(r'项目|项目书|需求说明', re.I)),
    ('课堂课件', re.compile(r'课件|ppt|幻灯片', re.I)),
]
_TAG_RULES = [
    ('定义', re.compile(r'定义|概念|是指')),
    ('定理', re.compile(r'定理|性质|公理')),
    ('公式', re.compile(r'[=∫∑≠√]|公式')),
    ('推导', re.compile(r'证明|推导|故得')),
    ('例题', re.compile(r'例题|例\s*\d|解题|求解')),
    ('条件', re.compile(r'必须|若|当且仅当|条件')),
    ('图表', re.compile(r'图表|坐标轴|示意图|→')),
    ('代码', re.compile(r'def |#include|function ')),
    ('实验', re.compile(r'实验|仪器')),
]

NOTIFY = """
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$n = New-Object System.Windows.Forms.NotifyIcon
$n.Icon = [System.Drawing.SystemIcons]::Information
$n.Visible = $true
$n.ShowBalloonTip(6500,'LocalRAG 归档结果',$env:LR_NOTICE,[System.Windows.Forms.ToolTipIcon]::Info)
Start-Sleep -Seconds 8
$n.Dispose()
"""


def sidecars(p: Path) -> list[Path]:
    return [safe(s) for ext in sorted(SIDE) if (s := p.with_suffix(ext)).is_file()]


def schema(conn) -> None:
    media_store.video_schema(conn)
    media_store.speech_schema(conn)
    conn.executescript("""
    create table if not exists intake(seq integer primary key,src text,dst text,h text,method text,why text,status text,ts integer);
    create index if not exists intake_dst on intake(dst,h);
    create table if not exists filing(path text primary key,h text,kind text,chapter text,tags text,fixed integer default 0);
    create table if not exists media_slot(path text primary key,kind text,seconds real,transcript text,frames text,state text default 'reserved');
    create table if not exists media_info(path text primary key,h text,mtime integer,bytes integer,body text);
    create index if not exists media_hash on media_info(h);
    create table if not exists ink(uid text primary key,version integer,spans text,model text,state text,ts integer);
    create table if not exists second_pass(uid text primary key,version integer,model text,body text,flags text,state text,ts integer);
    create table if not exists study_section(course text,chapter text,signature text,outline text,links text,primary key(course,chapter));
    """)


@contextlib.contextmanager
def connection():
    conn = connect(DB, timeout=12.0, row_factory=sqlite3.Row)
    try:
        if not table_exists(conn, 'video_pick'):
            schema(conn)
        with conn:
            yield conn
    finally:
        conn.close()


def reserved(name):
    # os.path.isreserved was added in Python 3.13.
    return os.path.isreserved(name) if hasattr(os.path, 'isreserved') else Path(name).is_reserved()


def safe(path) -> Path:
    p = Path(path)
    if not p.is_relative_to(docs) or not p.resolve().is_relative_to(docs.resolve()):
        raise ValueError('路径超出资料库')
    for part in p.relative_to(docs).parts:
        if not part or part in ('.', '..') or part != part.strip() or part.endswith('.') or reserved(part) or _RE_BAD_PART.search(part):
            raise ValueError('文件名无效')
    for d in (p, *p.parents):
        if d == docs:
            break
        if d.is_symlink() or d.is_junction():
            raise ValueError('不处理链接目录')
    return p


def course(p: Path) -> str:
    parts = p.relative_to(docs).parts
    return parts[0] if len(parts) > 1 else ''


def shown(k: str) -> str:
    if k == '基准测试' and (docs / k / '430页课件/思政ppt').is_dir():
        return '思想道德与法治'
    return k or '资料根目录'


def shelves() -> list[str]:
    if not docs.is_dir():
        return []
    return sorted(
        p.name for p in docs.iterdir()
        if p.is_dir() and not p.is_symlink() and not p.is_junction()
        and p.name.casefold() != INBOX.casefold() and not p.name.startswith('.')
    )


def shelf(k: str, create: bool = False) -> Path:
    if not k or len(k) > 90 or Path(k).name != k or k.startswith('.') or k.casefold() == INBOX.casefold():
        raise ValueError('请选择有效的一级知识库')
    p = safe(docs / k)
    if create:
        if any(shown(s).casefold() == k.casefold() for s in shelves()):
            raise ValueError('已存在同名知识库')
        p.mkdir()
    if not p.is_dir():
        raise ValueError('知识库不存在')
    return p


def guess(p: Path, text: str) -> tuple[str | None, str]:
    names = {shown(s): s for s in shelves()}
    for k in VOCAB:
        names.setdefault(k, k)
    norm = lambda t: _RE_WS.sub('', t.casefold())
    name = norm('/'.join(p.relative_to(docs / INBOX).parts))
    content = norm(text)
    results = []
    for label, folder in names.items():
        if len(label) < 2:
            continue
        tokens = list(dict.fromkeys([label, *VOCAB.get(label, [])]))
        matches = [t for t in tokens if norm(t) in name or norm(t) in content]
        if not matches:
            continue
        explicit = norm(label) in name
        score = (7 if explicit else 4 if norm(label) in content else 0) + sum(3 if norm(t) in name else 1 for t in matches)
        results.append((score, folder, '、'.join(matches[:4])))
    results.sort(reverse=True)
    if not results or results[0][0] < 3 or (len(results) > 1 and (results[1][0] >= 5 or results[0][0] - results[1][0] < 3)):
        return None, '归属不明确' if not results else '课程线索不足或冲突'
    _, folder, why = results[0]
    return folder, f'匹配 {why}'


def pending() -> list[Path]:
    base = docs / INBOX
    if not base.is_dir():
        return []
    safe(base)
    valid_exts = source.allowed | MEDIA
    return [p for p in base.rglob('*') if p.is_file() and not p.name.startswith('~$') and p.suffix.lower() in valid_exts]


def rel(p: Path) -> str:
    return p.relative_to(docs).as_posix()


def record(c, src: str, dst: str, h: str, method: str, why: str, status: str) -> int:
    return c.execute(
        'insert into intake(src,dst,h,method,why,status,ts) values(?,?,?,?,?,?,?)',
        (src, dst, h, method, why, status, int(time.time())),
    ).lastrowid


def recover(c) -> None:
    for seq, src, dst, h in c.execute("select seq,src,dst,h from intake where status='moving'"):
        a, b = safe(docs / src), safe(docs / dst)
        status = 'done' if not a.exists() and b.is_file() and key(b) == h else 'hold'
        if status == 'done':
            import material_notes
            material_notes.relocate(c, [(a, b)])
        c.execute('update intake set status=? where seq=?', (status, seq))


def move(c, p: Path, dest: Path, h: str, method: str, why: str) -> int:
    safe(p)
    safe(dest)
    if not p.is_file() or key(p) != h:
        raise ValueError('文件已变化，请刷新')
    if p == dest:
        raise ValueError('文件已在该目录')
    if dest.exists():
        raise ValueError('目标已有同名文件，未覆盖')
    if table_exists(c, 'unit'):
        if c.execute('select 1 from unit where name=? and h=? limit 1', (str(p.relative_to(docs)), h)).fetchone():
            raise ValueError('已有全量任务引用此原件，保留当前位置')
    dest.parent.mkdir(parents=True, exist_ok=True)
    seq_id = record(c, rel(p), rel(dest), h, method, why, 'moving')
    c.commit()
    moved = []
    try:
        if p.suffix.lower() in MEDIA:
            sides = sidecars(p)
            if sides and any(x != p and x.stem.casefold() == p.stem.casefold() and x.suffix.lower() in MEDIA for x in p.parent.iterdir()):
                raise ValueError('同名媒体共用字幕，请分别存放')
            for q in sides:
                target = safe(dest.with_suffix(q.suffix))
                if target.exists():
                    raise FileExistsError('目标已有同名字幕')
                q.rename(target)
                moved.append((q, target))
        p.rename(dest)
    except (OSError, ValueError):
        for q, target in reversed(moved):
            target.rename(q)
        c.execute("update intake set status='hold' where seq=?", (seq_id,))
        c.commit()
        raise
    import material_notes
    material_notes.relocate(c, [(p, dest)])
    c.execute("update intake set status='done' where seq=?", (seq_id,))
    c.commit()
    return seq_id


def process(c, gate) -> int:
    import pages3

    schema(c)
    with LOCK, pages3.Batch() as batch:
        recover(c)
        c.commit()
        todo = pending()
        results = []
        total = len(todo)
        for n, p in enumerate(todo, 1):
            if gate:
                gate(p, n, total, 1)
            safe(p)
            if hasattr(gate, 'checkpoint') and time.time() - p.stat().st_mtime < 2:
                raise InterruptedError('等待文件写入完成')
            h = key(p)
            rp = rel(p)
            if c.execute(
                "select 1 from intake where ((src=? and status='hold') or (dst=? and method='撤销' and status='done')) and h=?",
                (rp, rp, h),
            ).fetchone():
                continue
            try:
                is_media = p.suffix.lower() in MEDIA
                text = [media_v1.probe(p)['title']] if is_media else []
                if not is_media:
                    for page in range(1, min(pages3.length(p), 3) + 1):
                        if gate:
                            gate(p, n, total, page)
                        item = pages3.extract(p, page)
                        text.append(item['text'][:2200])
                        if pages3.needs_vision(item):
                            def guard():
                                if hasattr(gate, 'checkpoint'):
                                    gate.checkpoint()
                                elif gate:
                                    gate(p, n, total, page)

                            body = pages3.first_pass(p, page, item['uid'], batch, guard)
                            if not body:
                                raise ValueError('千问未完成整页识别，需确认归类')
                            text.append(body[:2200])
                k, why = guess(p, ' '.join(text))
                if not k:
                    raise ValueError(why)
                dst = shelf(k, not (docs / k).exists()) / p.relative_to(docs / INBOX)
                move(c, p, dst, h, '自动归类', why)
                results.append(shown(k))
            except InterruptedError:
                raise
            except Exception as exc:
                record(c, rp, '', h, '待确认', str(exc)[:140], 'hold')
                c.commit()
                results.append('待确认')
    if results:
        notify(results)
    return len(results)


def notify(results: list[str]) -> None:
    msg = '，'.join(f'{k} {v} 份' for k, v in Counter(results).items())[:170]
    try:
        subprocess.Popen(
            ['powershell.exe', '-NoProfile', '-NonInteractive', '-Command', NOTIFY],
            creationflags=subprocess.CREATE_NO_WINDOW,
            env={**os.environ, 'LR_NOTICE': msg},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        pass


def classify(p: Path, body: str) -> tuple[str, str, list[str]]:
    parts = p.relative_to(docs).parts
    title = '/'.join(parts[1:] if len(parts) > 1 else parts)
    default_kind = '课堂课件' if p.suffix.lower() in source.images | {'.pptx'} else '其他'
    kind = next((k for k, rx in _KIND_RULES if rx.search(title)), default_kind)
    chapter = parts[-2] if len(parts) > 2 else ''
    if not chapter:
        m = _RE_CHAPTER.search(body[:260])
        chapter = m[0].strip() if m else ('未分章' if p.suffix.lower() in source.images else p.stem)
    tags = [t for t, rx in _TAG_RULES if rx.search(body)]
    return kind, chapter, tags


def update(c, gate=None) -> None:
    import structure

    schema(c)
    with c:
        rows = c.execute('select path,h from stamp order by path').fetchall()
        total = len(rows)
        for j, (path, h) in enumerate(rows, 1):
            if gate and j % 15 == 1:
                gate(root, j, total, 0)
            p = Path(path)
            if not p.is_file() or course(p) == INBOX:
                continue
            old = c.execute('select h,fixed from filing where path=?', (path,)).fetchone()
            if old and old[0] == h and old[1]:
                continue
            body = ' '.join(
                ((structure.evidence(c, u) or {}).get('text', '') + ' ' + (structure.details(c, u) or {}).get('body', ''))[:1300]
                for u, in c.execute('select uid from source_page where path=? order by page limit 5', (path,))
            )
            kind, chapter, tags = classify(p, body)
            c.execute('insert or replace into filing values(?,?,?,?,?,0)', (path, h, kind, chapter, json.dumps(tags, ensure_ascii=False)))
        c.execute('delete from filing where not exists(select 1 from stamp s where s.path=filing.path and s.h=filing.h)')


def dashboard(data: list[dict]) -> dict:
    import usage3

    with connection() as c:
        filing = {x['path']: x for x in c.execute('select * from filing')}
        metrics: dict[str, dict] = {}
        if table_exists(c, 'source_page'):
            for r in c.execute("""
                select path, count(*) total, sum(visual) visual,
                       sum(case when o.state in ('candidate','verified') then 1 else 0 end) done,
                       sum(case when o.state='verified' or s.state in ('match','risk') then 1 else 0 end) audited,
                       sum(case when o.state='failed' or (s.state in ('risk','failed') and o.state!='verified') then 1 else 0 end) risks
                from source_page sp left join outline o using(uid)
                left join second_pass s on sp.uid=s.uid and o.updated=s.version group by path
            """):
                metrics[r['path']] = dict(r)
        for x in data:
            p = docs / x['path']
            ps = str(p)
            row = filing.get(ps) if x['status'] != 'pending' else None
            kind, chapter, tags = (row['kind'], row['chapter'], json.loads(row['tags'])) if row else classify(p, '')
            stats = metrics.get(ps, {}) if row else {}
            x.update(
                shelf=course(p), kind=kind, chapter=chapter, tags=tags,
                audited=stats.get('audited', 0), risks=stats.get('risks', 0),
                visual=stats.get('visual', 0), done=stats.get('done', 0),
            )
        records = [dict(x) for x in c.execute("select * from intake where status in ('done','undone') order by seq desc limit 80")]
        waiting = []
        for p in pending():
            safe(p)
            rp = rel(p)
            r = c.execute(
                "select why from intake where (src=? and status='hold') or (dst=? and method='撤销') order by seq desc limit 1",
                (rp, rp),
            ).fetchone()
            st = p.stat()
            waiting.append({'src': rp, 'why': r[0] if r else '等待本地分析', 'stamp': f'{st.st_mtime_ns}-{st.st_size}'})

        groups = [dict(x) for x in c.execute('select course,chapter,outline,links from study_section order by course,chapter')]
        groups.sort(key=lambda x: (x['course'], usage3.course_key(Path(x['chapter']) / 'unit')[0], source.natural(x['chapter'])))
        for x in groups:
            x['outline'] = json.loads(x['outline'])
            x['outline'].pop('pages', None)
            x['links'] = json.loads(x['links'])
        return {
            'libs': [{'key': k, 'name': shown(k)} for k in shelves()],
            'types': TYPES,
            'log': records,
            'inbox': waiting,
            'sections': groups,
            'media': media_v1.listing(c),
        }


def action(act: str, d: dict) -> dict:
    with LOCK, connection() as c:
        if act == 'create':
            shelf(d['shelf'].strip(), True)
        elif act == 'assign':
            p = safe(docs / d['src'])
            if course(p) != INBOX or not p.is_file():
                raise ValueError('待归档文件已变化')
            st = p.stat()
            if d['stamp'] != f'{st.st_mtime_ns}-{st.st_size}':
                raise ValueError('原件已变动')
            move(c, p, shelf(d['shelf']) / p.relative_to(docs / INBOX), key(p), '手动指定', '人工选择课程')
        elif act == 'undo':
            r = c.execute("select * from intake where seq=? and status='done' and method!='撤销'", (d['seq'],)).fetchone()
            if not r or r['src'] == r['dst'] or c.execute(
                "select 1 from intake where seq>? and status='done' and (src=? or dst=?)",
                (r['seq'], r['dst'], r['dst']),
            ).fetchone():
                raise ValueError('记录已变更')
            move(c, docs / r['dst'], docs / r['src'], r['h'], '撤销', '已撤销，等待手动指定')
            c.execute("update intake set status='undone' where seq=?", (r['seq'],))
        elif act == 'correct':
            p = safe(docs / d['src'])
            if not p.is_file() or key(p) != d['h']:
                raise ValueError('原件已变化，请刷新')
            kind, chapter = d['kind'], d['chapter'].strip()
            if kind not in TYPES or not chapter or len(chapter) > 140:
                raise ValueError('请检查分类和章节名称')
            tags = [t.strip() for t in d['tags'].replace('，', ',').split(',') if t.strip()][:20]
            to = d['shelf']
            if to != course(p):
                dest = shelf(to) / p.name
                move(c, p, dest, d['h'], '手动调整', '修改所属知识库')
                p = dest
            c.execute('insert or replace into filing values(?,?,?,?,?,1)', (str(p), d['h'], kind, chapter, json.dumps(tags, ensure_ascii=False)))
            c.execute('delete from study_section where course=?', (course(p),))
        else:
            raise ValueError('未知操作')
        if act in ('assign', 'undo'):
            media_v1.refresh(c)
    (root / 'Background/complete.json').unlink(missing_ok=True)
    return {'ok': True}


def reconcile(c, sources=None, *, media=None) -> bool:
    """Detect files moved/renamed/deleted in File Explorer and migrate DB paths by content hash."""
    import structure

    if not table_exists(c, 'stamp'):
        return False
    schema(c)
    if sources is None or media is None:
        documents, media = source.inventory()
        if sources is None:
            sources = documents
    present = {str(p) for p in sources}
    stamp_rows = {r[0]: (r[1], r[2]) for r in c.execute('select path,h,warn from stamp')}
    has_sp = table_exists(c, 'source_page')
    has_origin = table_exists(c, 'origin')
    sp_paths = {r[0] for r in c.execute('select distinct path from source_page')} if has_sp else set()
    filing_paths = {r[0] for r in c.execute('select path from filing')}
    all_db = set(stamp_rows) | sp_paths | filing_paths
    vanished = [p for p in all_db if p not in present and source.missing(Path(p))]
    untracked = [p for p in sources if str(p) not in stamp_rows]

    has_media = table_exists(c, 'media_slot')
    media_db = {r[0] for r in c.execute('select path from media_slot').fetchall()} if has_media else set()
    vanished_media = [p for p in media_db if source.missing(Path(p))]
    new_media = has_media and any(str(p) not in media_db for p in media)

    if not vanished and not untracked and not vanished_media and not new_media:
        return False

    changed = False
    vanished_by_h: dict[str, str | None] = {}
    for old in vanished:
        h = stamp_rows.get(old, (None,))[0]
        if not h and old in sp_paths:
            r = c.execute('select h from source_page where path=? limit 1', (old,)).fetchone()
            h = r[0] if r else None
        if h:
            vanished_by_h[h] = old if h not in vanished_by_h else None

    migrated: set[str] = set()
    affected_courses: set[str] = set()
    # Identical files can carry different labels. Infer moves only for unique pairs.
    candidates = {}
    if vanished_by_h:
        for new_p in untracked:
            try:
                h = key(new_p)
            except OSError:
                continue
            if vanished_by_h.get(h):
                candidates[h] = new_p if h not in candidates else None
    with c:
        for h, new_p in candidates.items():
            if new_p is None:
                continue
            old = vanished_by_h[h]
            new_s = str(new_p)
            import material_notes
            material_notes.relocate(c, [(Path(old), new_p)])
            migrated.add(old)
            changed = True
            try:
                affected_courses.add(course(Path(old)))
            except Exception:
                pass
            affected_courses.add(course(new_p))
            warn = stamp_rows.get(old, (h, ''))[1]
            if warn and warn.startswith(old):
                warn = new_s + warn[len(old):]
            c.execute('delete from stamp where path=?', (old,))
            c.execute('insert or replace into stamp values(?,?,?)', (new_s, h, warn))
            if sp_paths:
                c.execute('delete from source_page where path=?', (new_s,))
                c.execute('update source_page set path=? where path=?', (new_s, old))
            if has_origin:
                c.execute('delete from origin where path=?', (new_s,))
                c.execute('update origin set path=? where path=?', (new_s, old))
            frow = c.execute('select kind,chapter,tags,fixed from filing where path=?', (old,)).fetchone()
            c.execute('delete from filing where path=?', (old,))
            if frow:
                kind, chap, tags, fixed = frow
                if not fixed:
                    _, chap, _ = classify(new_p, '')
                c.execute('insert or replace into filing values(?,?,?,?,?,?)', (new_s, h, kind, chap, tags, fixed))

        for old in vanished:
            if old in migrated:
                continue
            changed = True
            try:
                affected_courses.add(course(Path(old)))
            except Exception:
                pass
            c.execute('delete from stamp where path=?', (old,))
            if sp_paths:
                c.execute('delete from source_page where path=?', (old,))
            if has_origin:
                c.execute('delete from origin where path=?', (old,))
            c.execute('delete from filing where path=?', (old,))

        for old in vanished_media:
            changed = True
            for tbl in ('media_info', 'media_slot', 'speech_link'):
                if table_exists(c, tbl):
                    c.execute(f'delete from {tbl} where path=?', (old,))

        if new_media:
            try:
                media_v1.refresh(c, media=media)
                changed = True
            except (InterruptedError, OSError):
                pass

        if changed:
            structure.prune(c)
            valid_courses = set(shelves())
            for k in affected_courses:
                if k:
                    c.execute('delete from study_section where course=?', (k,))
            for (k,) in c.execute('select distinct course from study_section').fetchall():
                if k not in valid_courses:
                    c.execute('delete from study_section where course=?', (k,))
    if changed:
        (root / 'Background/complete.json').unlink(missing_ok=True)
    return changed


def boundaries(scope: str, sources=None) -> None:
    ks = {course(p) for p in (source.files() if sources is None else sources)}
    if (docs / scope).resolve() == docs.resolve() and len(ks) > 1:
        raise ValueError('为避免跨课程混用，请指定一个知识库目录。可用 library 查看各课程。')
