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

from dbcore import ROOT, DATA, table_exists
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


def windows(start: int, end: int, span=24000):
    if span <= 900:
        raise ValueError('Window must exceed the 900 ms overlap')
    while start < end:
        stop = min(end, start + span)
        if end - stop < (950 if span == 24000 else 1700):
            stop = end
        yield start, stop
        if stop >= end:
            break
        start = stop - 900


def gaps(rows, duration: int, span=24000):
    cursor = 0
    for a, b, _ in rows:
        if a - cursor >= 350:
            yield from windows(cursor, a, span)
        cursor = max(cursor, b)
    if duration - cursor >= 350 or not rows:
        yield from windows(cursor, duration, span)


def resume_windows(rows, duration, done):
    # Keep the original grid for partially completed legacy jobs. Completed jobs
    # return earlier and never require a new cache key or duplicate entries.
    todo = list(gaps(rows, duration))
    if done and not done.issubset(todo):
        legacy = list(gaps(rows, duration, 22000))
        if not done.issubset(legacy):
            raise ValueError('已有片段与分段范围不一致，已保留原记录')
        return legacy
    return todo


def pcm(p: Path, idx: int, a: int, b: int) -> bytes:
    # Seeking exactly at a video boundary can skip up to a GOP of audio.
    # Decode a short preroll, restore the PTS origin, then cut on the output clock.
    seek = max(0, a - 2000)
    return run([
        '-ss', str(seek / 1000), '-format_whitelist', media.FORMATS,
        '-i', str(p), '-map', f'0:{idx}', '-ss', str((a - seek) / 1000),
        '-t', str((b - a) / 1000), '-vn', '-af', 'aresample=16000:async=1:first_pts=0',
        '-ar', '16000', '-ac', '1', '-f', 'f32le', 'pipe:1',
    ])


def compatible(candidate, baseline):
    if len(candidate) != 4 or candidate[2:] != baseline[2:]:
        return False
    # Normalize spacing and terminal sentence punctuation only, retaining numbers and signs.
    def canonical(t):
        return ' '.join(t.split()).rstrip('。.!！?？')
    return canonical(candidate[1]) == canonical(baseline[1])


class AudioWindow:
    """Per-batch PCM reuse for alignment, bounded even on multi-hour courses."""
    def __init__(self, limit=24 * 1024**2):
        from collections import OrderedDict
        self.chunks = OrderedDict()
        self.limit = limit
        self.size = 0

    def remember(self, key, buf):
        if len(buf) > self.limit or not buf:
            return
        self.take(key)
        while self.size + len(buf) > self.limit:
            self.size -= len(self.chunks.popitem(last=False)[1])
        self.chunks[key] = buf
        self.size += len(buf)

    def take(self, key):
        buf = self.chunks.pop(key, None)
        if buf is not None:
            self.size -= len(buf)
        return buf


def audio_chunks(p, track, todo, done, worker, gate, check):
    """Overlap at most one future FFmpeg decode with GPU work. SQLite stays on the caller."""
    from concurrent.futures import ThreadPoolExecutor
    pending = [(i, a, b) for i, (a, b) in enumerate(todo, 1) if (a, b) not in done]
    future = None
    with ThreadPoolExecutor(max_workers=1) as pool:
        for pos, (i, a, b) in enumerate(pending):
            if gate:
                if getattr(gate, 'progress', None):
                    gate.phase = '转写音频片段'
                    gate.progress.step = f'{clock(a)} – {clock(b)}'
                gate(p, i, len(todo), i)
            check()
            buf = future.result() if future is not None else pcm(p, track, a, b)
            future = None
            if pos + 1 < len(pending) and worker.provider in ('cuda', 'vulkan'):
                _, left, right = pending[pos + 1]
                future = pool.submit(pcm, p, track, left, right)
            yield a, b, buf


class Worker:
    def __init__(self):
        import asr_policy as policy
        self.proc = None
        legacy = DATA / 'V1/asr/Scripts/python.exe'
        self.py = os.environ.get('LOCALRAG_ASR_PYTHON') or (str(legacy) if legacy.exists() else sys.executable)
        self.model = policy.read_json(policy.BACKGROUND / 'asr.json').get('model', '0.6B')
        self.threads = policy.cpu_threads()
        self.guard = policy.Guard()
        self.provider = 'cpu'
        self.trial = None
        self.device = None
        self.baseline_proc = None
        self.disagreements = 0
        self.slot = policy.GpuSlot()
        self.audio_window = AudioWindow()
        self.next_probe = 0
        self.reason = '按本机资源分配'

    def close(self):
        self._stop(self.proc)
        self._stop(self.baseline_proc)
        self.proc = self.baseline_proc = None
        self.slot.release()

    @staticmethod
    def _stop(proc):
        if proc:
            try:
                proc.stdin.close()
            except OSError:
                pass
            try:
                proc.wait(3)
            except sp.TimeoutExpired:
                proc.kill()
                proc.wait()
            proc.stdout.close()

    def _run(self, raw):
        first = self.proc is None
        if first and self.provider != 'cpu' and not self.slot.acquire():
            raise RuntimeError('GPU 暂不可用')
        if first and self.provider == 'vulkan':
            import asr_vulkan
            self.proc = asr_vulkan.start(self.device, self.threads)
        if not self.proc:
            env = dict(os.environ, ANCHORRAG_WORKER_PROTOCOL='2',
                       ANCHORRAG_WORKER_DEVICE=self.provider,
                       ANCHORRAG_WORKER_THREADS=str(self.threads))
            self.proc = sp.Popen(
                [self.py, '-X', 'utf8', str(BASE / 'asr_worker.py')],
                stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL, env=env,
                creationflags=sp.CREATE_NO_WINDOW | sp.BELOW_NORMAL_PRIORITY_CLASS)
        proc = self.proc
        timer = threading.Timer(240, proc.kill)
        timer.start()
        try:
            if self.provider == 'vulkan':
                import asr_vulkan
                return asr_vulkan.run(proc, raw, first, self.device['name'])
            proc.stdin.write(struct.pack('<I', len(raw)) + raw)
            proc.stdin.flush()
            result = proc.stdout.readline()
            if not result:
                raise RuntimeError('语音引擎退出或超时')
            return json.loads(result)
        finally:
            timer.cancel()

    def _cpu(self, reason):
        self._stop(self.proc)
        self.proc, self.baseline_proc = self.baseline_proc, None
        self.slot.release()
        self.provider = 'cpu'
        self.reason = reason
        self.trial = False

    def _choose(self, policy):
        import asr_vulkan
        try:
            self.device = asr_vulkan.candidate(self.model)
        except (OSError, ValueError, KeyError, TypeError, sp.SubprocessError):
            self.device = None
        if self.device:
            opts = policy.read_json(policy.BACKGROUND / 'asr-runtime.json')
            if isinstance(opts, dict) and opts.get('provider') == 'vulkan':
                self.provider = 'vulkan'
                self.trial = False
                self.reason = self.device['description'] + ' · GPU 优先'
                # candidate() already checked the selected device and current free memory.
                import time
                self.next_probe = time.monotonic() + 20
            else:
                self.trial, self.reason = True, '等待 Vulkan 试转'
        else:
            self.trial, self.reason = policy.cuda_candidate(self.py, self.model)
            if not self.trial and asr_vulkan.EXE.exists() and self.reason != '已指定 CPU':
                self.reason = 'Vulkan 设备、供电、显存或模型不满足条件'

    def _available(self, policy):
        import asr_vulkan
        import time
        if policy.on_battery():
            return False
        if self.provider == 'cuda':
            return policy.gpu_room(self.model, True)
        if time.monotonic() < self.next_probe:
            return True
        self.next_probe = time.monotonic() + 20
        return any(d['name'] == self.device['name'] and d['memory_free'] >= 1536 * 2**20
                   for d in asr_vulkan.devices())

    def ask(self, raw):
        import asr_policy as policy
        import asr_vulkan
        self.guard.wait()
        if self.trial is None:
            self._choose(policy)
        if self.provider == 'cpu':
            count = policy.cpu_threads()
            if count < self.threads:
                self.close()
                self.threads = count
        baseline = None
        if self.provider == 'cpu':
            data = self._run(raw)
            if self.trial and len(raw) >= 3 * 64000 and data['result'][1] and not data['result'][2]:
                self.guard.wait()
                baseline = data
                self.trial = False
                if self.device and policy.psutil.virtual_memory().available >= 5 * 2**30:
                    self.baseline_proc, self.proc = self.proc, None
                else:
                    self.close()
                self.provider = 'vulkan' if self.device else 'cuda'
        if self.provider != 'cpu':
            name = self.device['description'] if self.device else 'CUDA'
            try:
                if not self._available(policy):
                    self._cpu('供电变化或显存不足，已释放 GPU')
                else:
                    data = self._run(raw)
                    if baseline and self.device and data['elapsed'] >= baseline['elapsed'] * .9:
                        # Vulkan driver shader compilation may dominate the first request.
                        if compatible(data['result'], baseline['result']):
                            self.guard.wait()
                            data = self._run(raw)
                    if self.provider == 'cuda' and not data['cuda']:
                        self._cpu('CUDA 未加载')
                    elif baseline:
                        self.next_probe = 0
                        if not self._available(policy):
                            self._cpu('试转后显存不足')
                        elif not compatible(data['result'], baseline['result']):
                            self.disagreements += 1
                            self._cpu('GPU 试转文本有差异，保留 CPU 结果')
                            if self.device and self.disagreements < 3:
                                self.trial = None
                        elif data['elapsed'] >= baseline['elapsed'] * .9:
                            self._cpu('GPU 试转提速不足 10%')
                        else:
                            self._stop(self.baseline_proc)
                            self.baseline_proc = None
                            self.reason = f"{name} · 试转 {baseline['elapsed']/max(.001, data['elapsed']):.1f} 倍速"
            except asr_vulkan.ReviewNeeded:
                if baseline is not None:
                    self._cpu('GPU 试转输出异常，保留 CPU 结果')
                else:
                    # The protocol delivered a terminal event. Keep the healthy GPU for the next segment.
                    cpu = Worker()
                    try:
                        data = cpu._run(raw)
                        policy.report('cpu', cpu.threads, '当前片段由 CPU 复核，下段继续 GPU',
                                      self.guard.temp, data['elapsed'], len(raw) / 64000)
                        return data['result']
                    finally:
                        cpu.close()
            except InterruptedError:
                raise
            except (OSError, RuntimeError, ValueError, KeyError, TypeError, sp.SubprocessError):
                self._cpu('GPU 运行失败或结果异常，已回退')
            if self.provider == 'cpu':
                data = baseline or self._run(raw)
        reason = self.reason + (' · Windows 节能调度' if data.get('eco') else '')
        policy.report(self.provider, self.threads, reason, self.guard.temp,
                      data['elapsed'], len(raw) / 64000)
        return data['result']


def save(c, job: str, a: int, b: int, src: str, raw: str, txt: str, flag: str = '', attempts=()) -> None:
    c.execute(
        'insert or replace into speech_part values(?,?,?,?,?,?,?,?)',
        (job, a, b, src, raw, txt, flag, json.dumps(attempts, ensure_ascii=False)),
    )


def stamp(p: Path) -> tuple[int, int, str]:
    s = p.stat()
    return s.st_mtime_ns, s.st_size, side_stamp(p)


def _shifted_prefix(left, right):
    """Candidate ASR window that starts one character before a repeated phrase."""
    if not left.endswith('。') or not re.match(r'[\u4e00-\u9fff]{5}',right):
        return ''
    if right[0] in '不无非未勿没莫别禁仅负正零一二两三四五六七八九十百千万亿':
        return ''
    for n in range(min(12,len(left)-1,len(right)-1),3,-1):
        head=right[1:n+1]
        if left.endswith(right[:n+1]+'。'):
            return ''
        if left.endswith(head+'。') and re.fullmatch(r'[\u4e00-\u9fff]+',head):
            return head
    return ''


def _confirmed_shift(left, right, attempts):
    if not attempts or attempts=='[]':
        return ''
    head=_shifted_prefix(left,right)
    if not head:
        return ''
    try:
        evidence=json.loads(attempts)
    except (TypeError, ValueError):
        return ''
    if not isinstance(evidence,list) or len(evidence)!=1 or not isinstance(evidence[0],str):
        return ''
    def letters(text):
        return re.sub(r'[，。！？、；\s]', '', text)
    before=letters(left)[:-len(head)]
    after=letters(right[len(head)+1:])
    if len(before)<3 or len(after)<3:
        return ''
    ref=letters(evidence[0])
    span=before[-3:]+head+after[:3]
    if ref.count(span)==1 and before[-3:]+right[0]+head not in ref:
        return head
    return ''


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

    done = {(a, b) for a, b in c.execute("select a,b from speech_part where job=? and src='asr'", (job,))}
    todo = resume_windows(rows, duration, done) if audio else []
    total_todo = len(todo)
    track = audio[0]['index'] if audio else None
    chunks = audio_chunks(p, track, todo, done, worker, gate, check)
    from contextlib import closing
    import qalign
    boundary_checks = c.execute(
        "select count(*) from speech_part where job=? and src='asr' and attempts!='[]'", (job,)
    ).fetchone()[0] if done else 0
    try:
        can_align = bool(todo) and qalign.ready()
    except (OSError, UnicodeError):
        can_align = False
    window_numbers = {start: i for i, (start, _) in enumerate(todo, 1)}
    with closing(chunks):
        for a, b, data in chunks:
            (raw, text, flag, tries), (start, end, mode) = audio_local.transcribe(worker, data)
            if mode == 'fallback' and '语音检测不可用，保留完整音频转写' not in warnings:
                warnings.append('语音检测不可用，保留完整音频转写')
            if len(data) / 64 < b - a - 500:
                flag = f'音轨短于时间区间 {flag}'
            check()
            if can_align and a and text and not flag and not tries and boundary_checks < 2:
                left = c.execute(
                    "select b,clean from speech_part where job=? and src='asr' and a<? and flag='' order by a desc limit 1",
                    (job, a),
                ).fetchone()
                if left and a < left[0] < b and _shifted_prefix(left[1], clean(text)):
                    boundary_checks += 1
                    if gate:
                        gate(p, window_numbers[a], total_todo, window_numbers[a])
                    try:
                        centered = pcm(p, track, max(0, a-2800), min(duration, left[0]+2800))
                        _, retry, issue, _ = worker.ask(centered)
                        if not issue and retry:
                            tries = [retry]
                    except InterruptedError:
                        raise
                    except (OSError, ValueError, RuntimeError, sp.SubprocessError):
                        warnings.append(f'{clock(a)} 分段衔接未复核，已保留原文')
                    check()
            save(c, job, a, b, 'asr', raw, clean(text), flag, tries)
            if text.strip() and audio_local.broadband_noise(data):
                mode += '+noise'
            c.execute('insert or replace into vad_span values(?,?,?,?,?,?)', (job, a, b, a + start // 16, min(b, a + end // 16), mode))
            c.commit()
            if text.strip() and not flag and len(data) >= 16000:
                worker.audio_window.remember((job, track, a, b), data)
    if gate and todo:
        gate(p, total_todo, total_todo, total_todo)

    count, risks = c.execute("select sum(clean!=''),sum(flag!='') from speech_part where job=?", (job,)).fetchone()
    if risks:
        warnings.append(f'{risks} 段需留意')
    noisy = c.execute(
        "select a from vad_span where job=? and mode like '%+noise' order by a limit 4", (job,)
    ).fetchall()
    if noisy:
        where = '、'.join(clock(row[0]) for row in noisy[:3])
        warnings.append(f'{where}{" 等" if len(noisy)>3 else ""} 附近可能有较强底噪，请核对原音中的术语、缩写与数字')
    if not count and audio:
        warnings.append('未检测到可用语音')
    result = 'risk' if risks else 'done' if count else 'silent'
    detail = '；'.join(warnings)
    c.execute('update speech_job set state=?,warning=? where job=?', (result, detail, job))
    set_state(result, detail)
    return detail


def batch(c, gate=None) -> list[str]:
    warnings, window = transcribe_batch(c, gate)
    return warnings + align_batch(c, gate, window)


def transcribe_batch(c, gate=None):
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
                if getattr(gate, 'progress', None):
                    gate.phase = '音视频转写'
                    gate.progress.step = ''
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

    return warnings, worker.audio_window


def align_batch(c, gate, window):
    warnings = []
    old_phase = getattr(gate, 'phase', None)
    try:
        if gate and hasattr(gate, '__dict__'):
            gate.phase = '校准语音时间'
        warnings += audio_local.backfill(c, gate, window)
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


def _common_head(text, body):
    for n in range(min(18,len(text)-1,len(body)),0,-1):
        head = body[:n]
        if not text.endswith(head+'。') or not re.fullmatch(r'[\u4e00-\u9fff]+',head):
            continue
        if n < 4:
            # A cut-off new sentence can be short. Keep the complete right-hand
            # sentence, including any negation, and require tighter timing.
            if not text.endswith('。'+head+'。') or len(body)<=n or not body[n].isalnum():
                continue
            if _RE_OVERLAP_GUARD.fullmatch(head):
                continue
        elif _RE_OVERLAP_GUARD.search(head):
            continue
        return head
    return ''


def _aligned_repeat(c, job, prior, current, shift=''):
    # Only collapse a punctuation-separated repeat when both windows independently
    # locate the same characters at the same time. Raw source rows stay intact.
    a,b,text = prior
    x,y,body = current
    if not (a < x < b < y and text.endswith('。')):
        return ''
    head = shift or _common_head(text, body)
    if not head or not table_exists(c,'word_time'):
        return ''
    n = len(head)
    def aligned(start,end,s,offset):
        row=c.execute("select sig,items from word_time where job=? and a=? and b=? and state='aligned'",
                      (job,start,end)).fetchone()
        if not row or row[0]!=audio_local.signature(s):
            return []
        try:
            items=json.loads(row[1])
            if not isinstance(items,list):
                return []
            return [(l-offset,u,v) for l,r,u,v in items if offset<=l<offset+n and r==l+1 and start<=u<v<=end]
        except (ValueError,TypeError):
            return []
    left=aligned(a,b,text,len(text)-1-n)
    right=aligned(x,y,body,int(bool(shift)))
    if len(left)!=n or len(right)!=n:
        return ''
    for i,((j,s,e),(k,t,f)) in enumerate(zip(left,right)):
        if i!=j or j!=k or max(abs(s-t),abs(e-f))>(60 if n<4 else 120) or min(e,f)<=max(s,t) or (n<4 and min(e,f)-max(s,t)<60):
            return ''
    return head


def compact(rows, *, connection=None, job=None) -> str:
    blocks = []
    prev = None
    for a, b, src, raw, txt, flag, attempts in rows:
        original = txt
        if not txt and not flag:
            continue
        if '$LANG' in txt or '<|im_' in txt:
            txt = '[无法识别]'
        joined = False
        if prev and not flag and not prev[3] and a < prev[1] and src == 'asr' and prev[2] == 'asr':
            if connection is not None and job and blocks and blocks[-1][1]==prev[1]:
                shift = _confirmed_shift(prev[5],txt,attempts)
                head = _aligned_repeat(connection,job,(prev[4],prev[1],prev[5]),(a,b,txt),shift)
                consumed = len(head) + int(bool(shift))
                if head and len(txt)>consumed and blocks[-1][3].endswith(head+'。'):
                    if len(head) < 4:
                        blocks[-1][3] = blocks[-1][3][:-len(head)-1]
                    elif b-blocks[-1][0]<=60000 and len(blocks[-1][3])+len(txt)<480:
                        blocks[-1][3] = blocks[-1][3][:-1]
                        txt = txt[consumed:]
                    else:
                        # Keep timestamps on both display blocks. A repeated
                        # prefix may be followed by the actual clause separator.
                        rest = txt[consumed:]
                        if rest.lstrip('，。'):
                            txt = rest.lstrip('，。')
                    joined = True
            if not joined:
                for i in range(min(18, len(prev[0]), len(txt)), 3, -1):
                    head = txt[:i]
                    if prev[0].endswith(head) and _RE_OVERLAP_SAFE.fullmatch(head) and not _RE_OVERLAP_GUARD.search(head):
                        txt = txt[i:]
                        break
        elif prev and a < prev[1] and src.startswith('sub:') and prev[2].startswith('sub:') and prev[0] == txt and not flag:
            continue
        prev = (clean(raw), b, src, flag, a, original)
        if not txt and not flag:
            continue
        kind = '语音' if src == 'asr' else '字幕'
        if (
            blocks and not flag and not blocks[-1][4] and blocks[-1][2] == kind
            and a - blocks[-1][1] <= 2000 and b - blocks[-1][0] <= 60000 and len(blocks[-1][3]) + len(txt) < 480
        ):
            blocks[-1][1] = max(b, blocks[-1][1])
            blocks[-1][3] += ('' if joined else ' ') + txt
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
        current = c.execute('select h from media_info where path=?', (str(p),)).fetchone()
        if not current or not p.is_file() or catalog.key(p) != current[0]:
            return {'state': 'pending', 'warning': '音视频原件已变化，请更新索引', 'next': None}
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
            out['text'] = compact(rows[:limit],connection=c,job=r[0])
        return audio_local.timing(c, r[0], out) if word_times else out
