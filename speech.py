"""V2 local, resumable media timeline. All times are milliseconds."""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import struct
import subprocess as sp
import sys
import threading
from pathlib import Path

from dbcore import ROOT, DATA
import audio_local
import media_v1 as media

BASE = ROOT
SIDE = {'.srt', '.vtt', '.ass', '.ssa'}
VERSION = 'v2.1'

_RE_SUB_TAG = re.compile(r'</?(?:b|i|u|font|s)(?:\s[^>]*)?>|{\\[^}]*}', re.I)
_RE_WS = re.compile(r'\s+')
_RE_SRT_BLOCK = re.compile(r'(?:\d+\n)?(\d+:\d\d:\d\d,\d{3}) --> (\d+:\d\d:\d\d,\d{3}).*?\n(.*)', re.S)
_RE_OVERLAP_SAFE = re.compile(r'[\u4e00-\u9fffA-Za-z ]+')
_RE_OVERLAP_GUARD = re.compile(r'不|无|非|未|除|仅|必须|禁止|如果|但是')


def schema(c) -> None:
    audio_local.schema(c)
    c.executescript("""
    create table if not exists speech_link(path text primary key,job text,h text,side text,detail text);
    create index if not exists speech_job_idx on speech_link(job);
    create table if not exists speech_job(job text primary key,duration integer,model text,source text,state text,warning text);
    create table if not exists speech_part(job text,a integer,b integer,src text,raw text,clean text,flag text,attempts text,primary key(job,a,b,src));
    """)


def sidecars(p: Path) -> list[Path]:
    import catalog

    return [catalog.safe(s) for ext in sorted(SIDE) if (s := p.with_suffix(ext)).is_file()]


def side_stamp(p: Path) -> str:
    return json.dumps([(q.name, q.stat().st_size, q.stat().st_mtime_ns) for q in sidecars(p)])


def run(args: list[str], timeout: int = 120) -> bytes:
    return sp.run(
        [media.exe('ffmpeg'), '-v', 'error', '-nostdin', '-protocol_whitelist', 'file,pipe', *args],
        stdout=sp.PIPE,
        stderr=sp.PIPE,
        timeout=timeout,
        check=True,
        creationflags=sp.CREATE_NO_WINDOW,
    ).stdout


def ms(t: str) -> int:
    h, m, s, f = map(int, re.split(r'[:,.]', t))
    return ((h * 60 + m) * 60 + s) * 1000 + f


def clock(n: int) -> str:
    s = n // 1000
    return f'{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}'


def clean(s: str) -> str:
    return _RE_WS.sub(' ', html.unescape(_RE_SUB_TAG.sub('', s))).strip()


def subtitles(p: Path, idx: int, duration: int) -> list[tuple[int, int, str]]:
    args = ['-i', str(p), '-map', f'0:{idx}', '-c:s', 'srt', '-f', 'srt', 'pipe:1']
    is_side = p.suffix.lower() in SIDE
    args = ['-format_whitelist', 'srt,webvtt,ass' if is_side else media.FORMATS, *args]
    try:
        data = run(args).decode('utf-8')
    except sp.CalledProcessError:
        if not is_side:
            raise
        data = run(['-sub_charenc', 'GB18030', *args]).decode('utf-8')
    rows = []
    for block in re.split(r'\n\s*\n', data.replace('\r', '').strip()):
        m = _RE_SRT_BLOCK.match(block)
        if not m:
            continue
        a, b, raw = ms(m[1]), min(duration, ms(m[2])), m[3]
        if b > a and clean(raw) and '\ufffd' not in raw:
            rows.append((a, b, raw))
    return sorted(rows)


def lang(track: dict) -> int:
    return 0 if track.get('tags', {}).get('language', '').lower() in ('zh', 'zho', 'chi', 'zh-cn', 'cmn') else 1


def timeline(p: Path, info: dict, duration: int):
    candidates = [(q, 0, q.name) for q in sidecars(p)]
    candidates.extend((p, t['index'], f'内嵌字幕轨 {t["index"]}') for t in sorted(info['subtitles'], key=lang))
    warnings = []
    for q, idx, label in candidates:
        try:
            rows = subtitles(q, idx, duration)
        except (sp.SubprocessError, UnicodeError):
            rows = []
        if rows:
            return rows, label, warnings
        warnings.append(f'{label} 无可用文字，已回退')
    return [], '无可用字幕', warnings


def windows(start: int, end: int):
    while start < end:
        stop = min(end, start + 22000)
        if end - stop < 1700:
            stop = end
        yield start, stop
        if stop >= end:
            break
        start = stop - 900


def gaps(rows, duration: int):
    cursor = 0
    for a, b, _ in rows:
        if a - cursor >= 350:
            yield from windows(cursor, a)
        cursor = max(cursor, b)
    if duration - cursor >= 350 or not rows:
        yield from windows(cursor, duration)


def pcm(p: Path, idx: int, a: int, b: int) -> bytes:
    return run([
        '-ss', str(a / 1000), '-format_whitelist', media.FORMATS,
        '-i', str(p), '-map', f'0:{idx}', '-t', str((b - a) / 1000),
        '-vn', '-ar', '16000', '-ac', '1', '-f', 'f32le', 'pipe:1',
    ])


class Worker:
    proc = None

    def close(self) -> None:
        if self.proc:
            self.proc.stdin.close()
            try:
                self.proc.wait(3)
            except sp.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
            self.proc.stdout.close()
            self.proc = None

    def ask(self, raw: bytes):
        if not self.proc:
            legacy = DATA / 'V1/asr/Scripts/python.exe'
            py = os.environ.get('LOCALRAG_ASR_PYTHON') or (str(legacy) if legacy.exists() else sys.executable)
            self.proc = sp.Popen(
                [py, '-X', 'utf8', str(BASE / 'asr_worker.py')],
                stdin=sp.PIPE,
                stdout=sp.PIPE,
                stderr=sp.DEVNULL,
                creationflags=sp.CREATE_NO_WINDOW,
            )
        proc = self.proc
        timer = threading.Timer(240, proc.kill)
        timer.start()
        try:
            proc.stdin.write(struct.pack('<I', len(raw)) + raw)
            proc.stdin.flush()
            result = proc.stdout.readline()
            if not result:
                raise RuntimeError('语音引擎退出或超时')
            return json.loads(result)
        finally:
            timer.cancel()


def save(c, job: str, a: int, b: int, src: str, raw: str, txt: str, flag: str = '', attempts=()) -> None:
    c.execute(
        'insert or replace into speech_part values(?,?,?,?,?,?,?,?)',
        (job, a, b, src, raw, txt, flag, json.dumps(attempts, ensure_ascii=False)),
    )


def stamp(p: Path) -> tuple[int, int, str]:
    s = p.stat()
    return s.st_mtime_ns, s.st_size, side_stamp(p)


def process(c, worker: Worker, item, gate) -> str:
    import catalog

    path, h, mtime, size, body = item
    p = Path(path)
    catalog.safe(p)
    initial = stamp(p)
    if initial[:2] != (mtime, size):
        raise InterruptedError('音视频已变化')
    info = json.loads(body)
    duration = round((info['seconds'] or 0) * 1000)
    cfg_file = DATA / 'Background/asr.json'
    cfg = cfg_file.read_bytes() if cfg_file.is_file() else b'{"model":"0.6B","threads":4}'
    job_key = [VERSION, h, hashlib.sha256(cfg).hexdigest(), [(s.suffix.lower(), catalog.key(s)) for s in sidecars(p)]]
    job = hashlib.sha256(json.dumps(job_key).encode()).hexdigest()

    def check():
        if stamp(p) != initial:
            raise InterruptedError('音视频或字幕已变化')

    def set_state(value: str, detail: str) -> None:
        check()
        c.execute('insert or replace into speech_link values(?,?,?,?,?)', (path, job, h, initial[2], detail))
        c.execute('update media_slot set state=? where path=?', (value, path))
        c.commit()

    prev = c.execute('select state,warning from speech_job where job=?', (job,)).fetchone()
    if prev and prev[0] in ('done', 'silent', 'risk'):
        set_state(*prev)
        return prev[1]

    if not duration and info['audio']:
        data = run(['-format_whitelist', media.FORMATS, '-i', str(p), '-map', '0:a:0', '-c:a', 'copy', '-progress', 'pipe:1', '-f', 'null', '-'])
        values = re.findall(rb'out_time_us=(\d+)', data)
        if values:
            duration = int(values[-1]) // 1000
    if not duration:
        set_state('failed', '时长未知，未转写')
        return '时长未知，未转写'

    rows, label, warnings = timeline(p, info, duration)
    audio = sorted(info['audio'], key=lang)
    if len(audio) > 1:
        warnings.append(f'多音轨，仅处理轨道 {audio[0]["index"]}')
    if len(info['subtitles']) + len(sidecars(p)) > 1:
        warnings.append('多份字幕，仅采用首个可读版本')
    if any(b - a > 30000 for a, b, _ in rows):
        warnings.append('有超过 30 秒的单条字幕，需留意时间轴')
    if not audio and not rows:
        warnings.append('无音轨和可用字幕')
    if audio:
        label += f' · 音轨 {audio[0]["index"]}'

    c.execute('insert or replace into speech_job values(?,?,?,?,?,?)', (job, duration, json.loads(cfg)['model'], label, 'running', ''))
    for i, (a, b, t) in enumerate(rows):
        save(c, job, a, b, f'sub:{i}', t, clean(t))
    set_state('running', '尚未处理完整')

    todo = list(gaps(rows, duration)) if audio else []
    done = {(a, b) for a, b in c.execute("select a,b from speech_part where job=? and src='asr'", (job,))}
    total_todo = len(todo)
    for i, (a, b) in enumerate(todo, 1):
        if (a, b) in done:
            continue
        if gate:
            gate(p, i, total_todo, i)
        check()
        data = pcm(p, audio[0]['index'], a, b)
        (raw, text, flag, tries), (start, end, mode) = audio_local.transcribe(worker, data)
        if mode == 'fallback' and '语音检测不可用，保留完整音频转写' not in warnings:
            warnings.append('语音检测不可用，保留完整音频转写')
        if len(data) / 64 < b - a - 500:
            flag = f'音轨短于时间区间 {flag}'
        check()
        save(c, job, a, b, 'asr', raw, clean(text), flag, tries)
        c.execute('insert or replace into vad_span values(?,?,?,?,?,?)', (job, a, b, a + start // 16, min(b, a + end // 16), mode))
        c.commit()
    if gate and todo:
        gate(p, total_todo, total_todo, total_todo)

    count, risks = c.execute("select sum(clean!=''),sum(flag!='') from speech_part where job=?", (job,)).fetchone()
    if risks:
        warnings.append(f'{risks} 段需留意')
    if not count and audio:
        warnings.append('未检测到可用语音')
    result = 'risk' if risks else 'done' if count else 'silent'
    detail = '；'.join(warnings)
    c.execute('update speech_job set state=?,warning=? where job=?', (result, detail, job))
    set_state(result, detail)
    return detail


def batch(c, gate=None) -> list[str]:
    schema(c)
    worker = Worker()
    warnings: list[str] = []
    items = c.execute(
        "select path,h,mtime,bytes,body from media_info join media_slot using(path) where h!='' and state!='error' order by path"
    ).fetchall()
    old_phase = getattr(gate, 'phase', None)
    try:
        if gate and hasattr(gate, '__dict__'):
            gate.phase = '音视频转写'
        for i, item in enumerate(items, 1):
            path = item[0]
            if gate:
                gate(Path(path), i, len(items), 1)
            try:
                message = process(c, worker, item, gate)
            except InterruptedError:
                c.rollback()
                c.execute("update media_slot set state='paused' where path=? and state='running'", (path,))
                c.commit()
                raise
            except Exception as exc:
                c.rollback()
                worker.close()
                message = f'转写失败，可重新处理 · {type(exc).__name__}'
                c.execute("update media_slot set state='failed' where path=?", (path,))
                c.execute('update speech_link set detail=? where path=?', (message, path))
                c.commit()
            if message:
                warnings.append(f'{Path(path).name} · {message}')
    finally:
        worker.close()
        if gate and hasattr(gate, '__dict__'):
            if old_phase is None:
                gate.__dict__.pop('phase', None)
            else:
                gate.phase = old_phase

    try:
        if gate and hasattr(gate, '__dict__'):
            gate.phase = '校准语音时间'
        warnings += audio_local.backfill(c, gate)
    except InterruptedError:
        raise
    except Exception as exc:
        c.rollback()
        warnings.append(f'语音对齐未完成，已保留片段时间 · {type(exc).__name__}')
    finally:
        if gate and hasattr(gate, '__dict__'):
            if old_phase is None:
                gate.__dict__.pop('phase', None)
            else:
                gate.phase = old_phase
    return warnings


def summary(c, path: str) -> dict:
    row = c.execute("""
        select l.job,l.detail,j.source,j.duration,j.model,count(p.a),sum(p.flag!=''),max(p.b)
        from speech_link l join media_info i on i.path=l.path and i.h=l.h
        join speech_job j using(job) left join speech_part p using(job)
        where l.path=? group by l.job
    """, (path,)).fetchone()
    if not row:
        return {}
    return {
        'detail': row[1], 'origin': row[2], 'duration': row[3], 'model': row[4],
        'parts': row[5], 'risks': row[6] or 0, 'until': row[7] or 0,
    }


def compact(rows) -> str:
    blocks = []
    prev = None
    for a, b, src, raw, txt, flag, _ in rows:
        if not txt and not flag:
            continue
        if '$LANG' in txt or '<|im_' in txt:
            txt = '[无法识别]'
        if prev and not flag and not prev[3] and a < prev[1] and src == 'asr' and prev[2] == 'asr':
            for i in range(min(18, len(prev[0]), len(txt)), 3, -1):
                head = txt[:i]
                if prev[0].endswith(head) and _RE_OVERLAP_SAFE.fullmatch(head) and not _RE_OVERLAP_GUARD.search(head):
                    txt = txt[i:]
                    break
        elif prev and a < prev[1] and src.startswith('sub:') and prev[2].startswith('sub:') and prev[0] == txt and not flag:
            continue
        prev = (clean(raw), b, src, flag)
        if not txt and not flag:
            continue
        kind = '语音' if src == 'asr' else '字幕'
        if (
            blocks and not flag and not blocks[-1][4] and blocks[-1][2] == kind
            and a - blocks[-1][1] <= 2000 and b - blocks[-1][0] <= 60000 and len(blocks[-1][3]) + len(txt) < 480
        ):
            blocks[-1][1] = max(b, blocks[-1][1])
            blocks[-1][3] += ' ' + txt
        else:
            blocks.append([a, b, kind, txt, flag])
    return '\n'.join(f'{clock(a)}–{clock(b)} {kind} {text}' + (f' ⚠{flag}' if flag else '') for a, b, kind, text, flag in blocks)


def read_media(
    path: str = '',
    start_ms: int = 0,
    end_ms: int = 0,
    cursor: int = 0,
    raw: bool = False,
    limit: int = 80,
    visual: bool = True,
    pack_repeats: bool = True,
    word_times: bool = False,
) -> dict:
    """仅本地数据库。path 为空列出音视频，或传 Documents 下相对文件路径。默认按时间输出紧凑转录，沿 next 读到 null 才遍历完整。raw=true 按毫秒区间查原始字幕、识别结果及重试。如有 repeat_lines，独立编号须按本批字典展开。av_candidates 为语音或字幕起点→候选帧时间，仅作关联线索。word_times=true 按需获取已有字词起止毫秒，会返回原始记录。视频默认融合本地关键帧记录，visual=false 仅取语音或字幕。检查 state、visual.state 和 warning，未完成不能视为全量。画面时间为采样点，非逐帧覆盖。"""
    import catalog

    if word_times:
        raw = True
    if min(start_ms, end_ms, cursor) < 0 or (end_ms and end_ms <= start_ms):
        raise ValueError('时间范围或游标无效')
    limit = max(1, min(150, limit))
    with catalog.connection() as c:
        if not path:
            data = c.execute('select path,seconds,state from media_slot order by path limit ? offset ?', (limit + 1, cursor)).fetchall()
            return {
                'files': [[catalog.rel(Path(p)), t, s] for p, t, s in data[:limit]],
                'next': cursor + limit if len(data) > limit else None,
            }
        p = catalog.safe(catalog.docs / path)
        r = c.execute("""
            select l.job,i.mtime,i.bytes,l.side,m.state,l.detail,j.duration,j.source
            from speech_link l join media_info i on l.path=i.path and l.h=i.h
            join media_slot m on m.path=i.path join speech_job j on j.job=l.job where l.path=?
        """, (str(p),)).fetchone()
        if visual:
            import video3

            meta = c.execute(
                'select h,mtime,bytes,seconds from media_info join media_slot using(path) where path=? and kind=? and mtime>=0',
                (str(p), '视频'),
            ).fetchone()
            if meta and p.is_file() and (p.stat().st_mtime_ns, p.stat().st_size) == tuple(meta[1:3]):
                ok = r and stamp(p) == tuple(r[1:4]) and r[4] not in ('failed', 'error', 'pending')
                out = {
                    'path': catalog.rel(p),
                    'state': r[4] if ok else 'pending',
                    'warning': r[5] if ok else '音轨未就绪或字幕已变更',
                    'origin': r[7] if ok else '',
                    'duration_ms': r[6] if ok else round((meta[3] or 0) * 1000),
                }
                result = video3.joined(c, meta[0], out, r[0] if ok else None, start_ms, end_ms, cursor, raw, limit)
                if word_times:
                    return audio_local.timing(c, r[0] if ok else None, result)
                return video3.pack(result) if pack_repeats and not raw else result

        if not r or not p.is_file() or stamp(p) != tuple(r[1:4]) or r[4] in ('failed', 'error', 'pending'):
            return {'state': 'pending', 'warning': '资料未处理、转写失败或来源有变化，请更新索引', 'next': None}
        rows = c.execute(
            'select a,b,src,raw,clean,flag,attempts from speech_part where job=? and b>? and a<? order by a,b,src limit ? offset ?',
            (r[0], start_ms, end_ms or r[6], limit + 1, cursor),
        ).fetchall()
        out = {
            'path': catalog.rel(p), 'state': r[4], 'warning': r[5],
            'origin': r[7], 'duration_ms': r[6],
            'next': cursor + limit if len(rows) > limit else None,
        }
        if raw:
            out['segments'] = [
                {'start_ms': a, 'end_ms': b, 'source': src, 'text': t, 'flag': f, 'attempts': json.loads(tries)}
                for a, b, src, t, _, f, tries in rows[:limit]
            ]
        else:
            out['text'] = compact(rows[:limit])
        return audio_local.timing(c, r[0], out) if word_times else out
