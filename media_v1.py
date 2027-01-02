"""Local media intake. Never treat metadata as transcribed evidence."""
from __future__ import annotations

import json
from pathlib import Path

from document_paths import MEDIA
from media_decode import FORMATS, exe, probe


def sidecars(p: Path) -> list[Path]:
    import catalog

    return catalog.sidecars(p)


def side_stamp(p: Path) -> str:
    return json.dumps([(q.name, q.stat().st_size, q.stat().st_mtime_ns) for q in sidecars(p)])


def stamp(p: Path) -> tuple[int, int, str]:
    s = p.stat()
    return s.st_mtime_ns, s.st_size, side_stamp(p)


def register(c, p: Path, h: str | None = None, info: dict | None = None, *, verify_legacy=False) -> None:
    import source

    path = str(p)
    s = p.stat()
    old = c.execute('select h,mtime,bytes,body from media_info where path=?', (path,)).fetchone()
    revision = list(source.revision(p))
    if old and tuple(old[1:3]) == (s.st_mtime_ns, s.st_size) and old[0] and not h:
        previous = json.loads(old[3])
        signature = previous.get('_revision')
        if (signature == revision and revision[-1]) or (signature is None and not verify_legacy):
            return
        h = source.key(p)
        if h == old[0]:
            previous['_revision'] = revision
            c.execute('update media_info set body=? where path=?', (json.dumps(previous), path))
            return
    try:
        info = info or probe(p)
        h = h or source.key(p)
        state = 'pending' if info['audio'] or info['subtitles'] else 'silent'
    except ValueError as exc:
        info = {'kind': '媒体', 'seconds': None, 'error': str(exc)}
        state = 'error'
        h = ''
    info = dict(info, _revision=revision)
    if (s.st_mtime_ns, s.st_size) != tuple(revision[:2]) or list(source.revision(p)) != revision:
        raise InterruptedError('等待媒体文件写入完成')
    if old and old[0] and state == 'error':
        c.execute("update media_slot set state='error' where path=?", (path,))
        c.execute('update media_info set body=?,mtime=-1 where path=?', (json.dumps(info), path))
        return
    if old and old[0] != h:
        c.execute('delete from media_slot where path=?', (path,))
    c.execute('insert or replace into media_info values(?,?,?,?,?)', (path, h, s.st_mtime_ns, s.st_size, json.dumps(info, ensure_ascii=False)))
    c.execute(
        """insert into media_slot(path,kind,seconds,state) values(?,?,?,?)
           on conflict(path) do update set kind=excluded.kind, seconds=excluded.seconds,
           state=case when media_slot.state in ('reserved','error') then excluded.state else media_slot.state end""",
        (path, info['kind'], info['seconds'], state),
    )


def refresh(c, gate=None, *, verify_legacy=False, media=None) -> None:
    import catalog
    import source

    with catalog.LOCK:
        files = source.inventory()[1] if media is None else media
        total = len(files)
        for i, p in enumerate(files, 1):
            catalog.safe(p)
            if gate:
                gate(p, i, total, 1)
            try:
                register(c, p, verify_legacy=verify_legacy)
            except FileNotFoundError:
                continue
            c.commit()
        for (path,) in c.execute('select path from media_slot').fetchall():
            if source.missing(Path(path)):
                row = c.execute('select h from media_info where path=?', (path,)).fetchone()
                if row and row[0]:
                    c.execute(
                        """update media_slot set (transcript,frames,state)=(select transcript,frames,state from media_slot where path=?)
                           where path in (select path from media_info where h=?) and state='pending' and transcript is null and frames is null""",
                        (path, row[0]),
                    )
                c.execute('delete from media_info where path=?', (path,))
                c.execute('delete from media_slot where path=?', (path,))
        c.commit()


def listing(c) -> list[dict]:
    import source
    import media_store

    out = []
    for path, size, body, state, h, copies in c.execute(
        'select path,bytes,body,state,h,count(*) over(partition by h) from media_info join media_slot using(path) order by path'
    ):
        parsed = json.loads(body)
        parsed.pop('_revision', None)
        out.append({
            **parsed,
            'path': Path(path).relative_to(source.docs).as_posix(),
            'size': size,
            'state': state,
            'speech': media_store.summary(c, path),
            'visual': media_store.status(c, h) if parsed.get('video') else None,
            'copies': copies if state != 'error' else 1,
        })
    return out
