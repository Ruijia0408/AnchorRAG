"""Conservative edge silence detection. No samples are removed inside a voiced interval."""
from __future__ import annotations

import functools
import hashlib
import json
import logging
import re
from pathlib import Path

import numpy as np
import onnxruntime as ort

from dbcore import MODELS, table_exists

VAD = MODELS / 'silero-vad/silero_vad.onnx'
SHA = 'f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31'

_RE_PHRASE_PUNCT = re.compile(r'[，。；！？,!?;]|\.(?:\s|$)')
_RE_TRACK_IDX = re.compile(r'音轨 (\d+)$')


def schema(c) -> None:
    c.execute('create table if not exists vad_span(job text,a integer,b integer,used_a integer,used_b integer,mode text,primary key(job,a,b))')
    c.execute('create table if not exists word_time(job text,a integer,b integer,sig text,state text,items text,primary key(job,a,b))')


@functools.lru_cache(1)
def detector():
    if hashlib.sha256(VAD.read_bytes()).hexdigest() != SHA:
        raise ValueError('VAD 权重不匹配')
    opt = ort.SessionOptions()
    opt.intra_op_num_threads = 1
    opt.add_session_config_entry('session.intra_op.allow_spinning', '0')
    opt.inter_op_num_threads = 1
    return ort.InferenceSession(str(VAD), opt, providers=['CPUExecutionProvider'])


def bounds(raw: bytes) -> tuple[int, int, str]:
    x = np.frombuffer(raw, dtype='<f4')
    if len(x) < 32000:
        return 0, len(x), 'short'
    if not np.any(x):
        return 0, 0, 'digital'
    try:
        model = detector()
        state = np.zeros((2, 1, 128), np.float32)
        sr = np.array(16000, dtype=np.int64)
        audio = np.pad(x, (64, (-len(x)) % 512))
        peak = np.max(np.abs(x))
        boost = min(25.0, 0.65 / max(float(peak), 1e-8))
        if boost > 1:
            audio *= boost
        score = []
        for i in range(0, len(x), 512):
            prob, state = model.run(None, {'input': audio[None, i:i + 576], 'state': state, 'sr': sr})
            score.append(float(prob[0, 0]))
        prob = np.array(score)
        chunks = audio[64:].reshape(-1, 512)
        energy = np.sqrt(np.mean(chunks * chunks, axis=1))
        noise = np.percentile(energy, 15)
        active = np.where((prob > 0.13) | (energy > max(0.00035, noise * 2.2)))[0]
        if not len(active):
            if peak < 0.004 and prob.max() < 0.12 and np.mean(prob) < 0.035 and np.max(energy) < max(noise * 1.3, 0.0002):
                return 0, 0, 'quiet'
            return 0, len(x), 'uncertain'
        left = max(0, int(active[0]) * 512 - 11200)
        right = min(len(x), (int(active[-1]) + 1) * 512 + 11200)
        if left + len(x) - right < 24000:
            return 0, len(x), 'full'
        return left, right, 'trim'
    except Exception as exc:
        logging.getLogger(__name__).warning('VAD 回退原始音频 %s', type(exc).__name__)
        return 0, len(x), 'fallback'


def broadband_noise(raw: bytes) -> bool:
    """Conservative warning only; never filter samples or change word times."""
    x = np.frombuffer(raw, dtype='<f4')
    if len(x) < 32000:
        return False
    frames = x[:len(x)//512*512].reshape(-1, 512)
    power = np.mean(frames * frames, axis=1)
    floor = np.percentile(power, 15)
    if floor < max(1e-6, 0.16 * np.mean(power)):
        return False
    # Broadband noise persists even in the quieter frames, unlike a sustained tone.
    quiet = power <= floor
    diff = np.diff(frames[quiet], axis=1)
    return bool(np.median(np.mean(diff * diff, axis=1) / np.maximum(power[quiet], 1e-12)) >= 1.2)


def transcribe(worker, raw: bytes):
    start, end, mode = bounds(raw)
    if mode in ('quiet', 'digital'):
        return ('', '', '', []), (start, end, mode)
    result = worker.ask(raw[start * 4:end * 4])
    if mode == 'trim' and (result[2] or not result[1].strip()):
        result = worker.ask(raw)
        start, end, mode = 0, len(raw) // 4, 'retry_full'
    return result, (start, end, mode)


def signature(text: str) -> str:
    import qalign

    # Only invalidate legacy length-based skips. Keep old successful word times.
    version = qalign.VERSION + ('-long1' if len(text) > 420 else '')
    return hashlib.sha256((f'{version}\0{text}').encode('utf-8')).hexdigest()


def saved(c, job: str | None) -> dict:
    if not job or not table_exists(c, 'word_time'):
        return {}
    return {
        (a, b): (sig, json.loads(data))
        for a, b, sig, data in c.execute("select a,b,sig,items from word_time where job=? and state='aligned'", (job,))
    }


def timing(c, job: str | None, result: dict) -> dict:
    if not job or not result.get('segments'):
        return result
    values = saved(c, job)
    if not values:
        return result
    for part in result['segments']:
        if part['source'] != 'asr':
            continue
        a, b = part['start_ms'], part['end_ms']
        entry = values.get((a, b))
        if entry:
            row = c.execute("select clean from speech_part where job=? and a=? and b=? and src='asr'", (job, a, b)).fetchone()
            if row and signature(row[0]) == entry[0]:
                part['words'] = [[row[0][l:r], s, e] for l, r, s, e in entry[1]]
    return result


def phrases(text: str, a: int, b: int, entry) -> list[tuple[int, int, str]]:
    if not entry or signature(text) != entry[0]:
        return [(a, b, text)]
    groups = []
    cur = []
    last_char,last_time=0,a
    for token in entry[1]:
        # Timings are hints. A stale or out-of-window alignment must not move the citation.
        if (not isinstance(token,(tuple,list)) or len(token)!=4 or
                any(type(x) is not int for x in token) or
                not last_char<=token[0]<token[1]<=len(text) or
                not last_time<=token[2]<token[3]<=b):
            return [(a,b,text)]
        last_char,last_time=token[1],token[3]
        if cur:
            gap = text[cur[-1][1]:token[0]]
            decimal = gap == '.' and text[cur[-1][1] - 1].isdigit() and text[token[0]].isdigit()
            if not decimal and (_RE_PHRASE_PUNCT.search(gap) or token[2] - cur[-1][3] > 650 or token[2] - cur[0][2] > 6500):
                if len(cur) >= 3 and token[2] > cur[0][2]:
                    groups.append(cur)
                    cur = []
        cur.append(token)
    if cur:
        if len(cur) < 3 and groups:
            groups[-1].extend(cur)
        else:
            groups.append(cur)
    if len(groups) < 2:
        return [(a, b, text)]
    # The aligner omits punctuation and mathematical operators. Partition the
    # original string without dropping a sign, decimal point or a unit.
    cuts=[0]
    for left,right in zip(groups,groups[1:]):
        end=left[-1][1]
        gap=text[end:right[0][0]]
        delimiter=re.match(r'[\s，。；！？,;!?、：:]*',gap)
        cuts.append(end+delimiter.end())
    cuts.append(len(text))
    return [(g[0][2],g[-1][3],text[i:j]) for g,i,j in zip(groups,cuts,cuts[1:])]


def backfill(c, gate=None, audio_window=None) -> list[str]:
    import qalign

    schema(c)
    if not qalign.ready():
        return []
    from asr_policy import Guard
    guard = Guard()
    from contextlib import closing
    from align_dml import Engine
    with closing(Engine()) as engine:
        return _fill(c, gate, audio_window, engine, guard)


def _fill(c, gate, audio_window, engine, guard):
    import catalog
    import speech
    warnings = []
    rows = c.execute("""
        select l.job,l.path,l.h,l.side,j.source,i.mtime,i.bytes from speech_link l
        join speech_job j on j.job=l.job join media_info i on i.path=l.path and i.h=l.h
        join media_slot m on m.path=l.path where m.state in ('done','risk')
    """).fetchall()
    for job, path, h, side, origin, mtime, size in rows:
        q = _RE_TRACK_IDX.search(origin)
        if not q:
            continue
        p = catalog.safe(Path(path))
        if not p.is_file() or speech.stamp(p) != (mtime, size, side):
            continue
        parts = c.execute("""
            select s.a,s.b,s.clean,w.sig from speech_part s left join word_time w using(job,a,b)
            where s.job=? and s.src='asr' and s.clean!='' and s.flag='' order by s.a
        """, (job,)).fetchall()
        todo = []
        for a, b, text, old in parts:
            sig = signature(text)
            if old != sig:
                todo.append((a, b, text, sig))
        total = len(todo)
        for i, (a, b, text, sig) in enumerate(todo, 1):
            if gate:
                gate(p, i, total, i)
            guard.wait()
            track = int(q[1])
            buf = audio_window.take((job, track, a, b)) if audio_window is not None else None
            if buf is None:
                buf = speech.pcm(p, track, a, b)
            if len(buf) < 16000:
                continue
            items = engine.align(buf, text, a, total)
            if not p.is_file() or speech.stamp(p) != (mtime, size, side):
                raise InterruptedError('媒体已变化')
            if items and items[-1][-1] > b + 10:
                items = []
            c.execute(
                'insert or replace into word_time values(?,?,?,?,?,?)',
                (job, a, b, sig, 'aligned' if items else 'segment', json.dumps(items, separators=(',', ':'))),
            )
            c.commit()
            if not items:
                warnings.append(f'{p.name} · {speech.clock(a)} 使用片段时间')
    return warnings
