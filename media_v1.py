"""Local media intake. Never treat metadata as transcribed evidence."""
from __future__ import annotations

import functools
import json
import math
import shutil
import subprocess
from pathlib import Path

MEDIA = set('.mp4 .m4v .mkv .mov .webm .avi .mp3 .m4a .wav .flac .aac .opus .ogg .m4b .wma .wmv .ts'.split())
FORMATS = 'mov,mp4,m4a,3gp,3g2,mj2,matroska,webm,avi,mp3,wav,flac,aac,ogg,asf,mpegts'


@functools.cache
def exe(name: str) -> str:
    from dbcore import ENGINE
    local = ENGINE / f'{name}.exe'
    found = str(local) if local.is_file() else (shutil.which(name) or str(Path('C:/msys64/ucrt64/bin') / f'{name}.exe'))
    if not Path(found).is_file():
        raise ValueError(f'缺少 {name}（请安装 FFmpeg 或将 {name}.exe 放入 engine/ 目录）')
    return found


def probe(path: Path) -> dict:
    try:
        res = subprocess.run(
            [
                exe('ffprobe'), '-v', 'error',
                '-protocol_whitelist', 'file,pipe',
                '-format_whitelist', FORMATS,
                '-show_entries', 'format=format_name,duration:format_tags=title:stream=index,codec_name,codec_type,width,height,sample_rate,channels,duration:stream_tags=language:stream_disposition=attached_pic',
                '-of', 'json', str(path.resolve()),
            ],
            capture_output=True,
            timeout=60,
            creationflags=subprocess.CREATE_NO_WINDOW,
            check=True,
        )
        obj = json.loads(res.stdout)
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        raise ValueError('媒体无法读取，请检查格式、文件完整性和 FFprobe') from exc

    fmt = obj.get('format', {})
    streams = [s for s in obj.get('streams', []) if not s.get('disposition', {}).get('attached_pic')]
    v = [s for s in streams if s.get('codec_type') == 'video']
    a = [s for s in streams if s.get('codec_type') == 'audio']
    subs = [s for s in streams if s.get('codec_type') == 'subtitle']
    if not (v or a):
        raise ValueError('无可用音视频轨道')
    length = max(
        (float(x.get('duration', 0)) for x in [fmt, *streams] if str(x.get('duration', '')).replace('.', '', 1).isdigit()),
        default=0.0,
    )
    return {
        'kind': '视频' if v else '音频',
        'seconds': length if math.isfinite(length) and length > 0 else None,
        'title': fmt.get('tags', {}).get('title', '')[:180],
        'container': fmt.get('format_name'),
        'video': v,
        'audio': a,
        'subtitles': subs,
    }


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


def refresh(c, gate=None, *, verify_legacy=False) -> None:
    import catalog
    import source

    with catalog.LOCK:
        files = [
            p for p in source.docs.rglob('*')
            if p.suffix.lower() in MEDIA and p.is_file() and catalog.course(p) != catalog.INBOX and not p.name.startswith('~$')
        ]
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
    import speech
    import video3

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
            'speech': speech.summary(c, path),
            'visual': video3.status(c, h) if parsed.get('video') else None,
            'copies': copies if state != 'error' else 1,
        })
    return out
