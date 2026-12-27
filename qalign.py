"""Offline CPU alignment for Qwen3 ForcedAligner INT8. No network or model downloads."""
from __future__ import annotations

import functools
import hashlib
import json
import re

import numpy as np

from dbcore import MODELS

DIR = MODELS / 'Qwen3-ForcedAligner-0.6B-INT8'
GRAPH = DIR / 'forced_aligner.onnx'
DATA = DIR / 'forced_aligner.onnx.data'
VERSION = 'fa80-1'
MARK = DIR / 'validated.txt'

_RE_UNITS = re.compile(r"[\u3400-\u9fff]|[a-zA-Z0-9]+(?:'[a-zA-Z]+)*|[^\W_]")
_RE_PIECE = re.compile(r'\d|[^\d]+')
_GRAPH_SHA = '94e31dbdc36d84e458239b7cd84981bc8f02118abba9acab55265dfda8cdc10e'
_DATA_SHA = 'bed1976324697c271a5e30f3c58c44235002f1632c13ec6bd5529cae6b3102b9'


def ready() -> bool:
    return (
        MARK.is_file()
        and MARK.read_text(encoding='ascii') == VERSION
        and GRAPH.exists()
        and DATA.exists()
        and DATA.stat().st_size == 955605760
    )


@functools.lru_cache(1)
def filters() -> np.ndarray:
    hz = np.linspace(0, 8000, 201)
    m = np.linspace(0, 15 + np.log(8) * 27 / np.log(6.4), 130)
    f = np.where(m < 15, m * 200 / 3, 1000 * np.exp((m - 15) * np.log(6.4) / 27))
    left = (hz - f[:-2, None]) / (f[1:-1] - f[:-2])[:, None]
    right = (f[2:, None] - hz) / (f[2:] - f[1:-1])[:, None]
    return (np.maximum(0, np.minimum(left, right)) * 2 / (f[2:] - f[:-2])[:, None]).astype(np.float32)


def mel(x: np.ndarray) -> np.ndarray:
    y = np.pad(x, (200, 200), mode='reflect')
    frames = np.lib.stride_tricks.sliding_window_view(y, 400)[::160][:-1]
    power = abs(np.fft.rfft(frames * np.hanning(401)[:-1])) ** 2
    z = np.log10(np.maximum(filters() @ power.astype('float32').T, 1e-10))
    return ((np.maximum(z, z.max() - 8) + 4) * 0.25)[None].astype(np.float32)


def units(text: str) -> list[tuple[str, int, int]]:
    return [(w[0], w.start(), w.end()) for w in _RE_UNITS.finditer(text)]


@functools.lru_cache(1)
def vocab():
    table = json.loads((DIR / 'vocab.json').read_bytes())
    ranks = {
        tuple(line.split()): i
        for i, line in enumerate((DIR / 'merges.txt').read_text(encoding='utf-8').splitlines())
        if not line.startswith('#version')
    }
    chars = list(range(33, 127)) + list(range(161, 173)) + list(range(174, 256))
    others = [i for i in range(256) if i not in chars]
    symbols = {i: chr(i) for i in chars}
    symbols.update({i: chr(256 + j) for j, i in enumerate(others)})
    return table, ranks, symbols


@functools.lru_cache(4096)
def encode(word: str) -> list[int]:
    table, ranks, symbols = vocab()
    result = []
    for piece in _RE_PIECE.findall(word):
        parts = [symbols[b] for b in piece.encode()]
        while len(parts) > 1:
            choices = [(ranks.get(t, 10**8), t) for t in zip(parts, parts[1:])]
            score, pair = min(choices, key=lambda x: x[0])
            if score == 10**8:
                break
            out = []
            i = 0
            while i < len(parts):
                if tuple(parts[i:i + 2]) == pair:
                    out.append(''.join(pair))
                    i += 2
                else:
                    out.append(parts[i])
                    i += 1
            parts = out
        result.extend(table[x] for x in parts)
    return result


def inputs(raw: bytes, text: str):
    x = np.frombuffer(raw, dtype='<f4')
    z = mel(x)
    n = z.shape[2]
    audio = n // 100 * 13 + (n % 100 + 7) // 8
    words = units(text)
    ids = [151669] + [151676] * audio + [151670]
    for token, _, _ in words:
        ids += encode(token) + [151705, 151705]
    ids_arr = np.array([ids], dtype=np.int64)
    return words, {
        'input_ids': ids_arr,
        'input_features': z,
        'attention_mask': np.ones_like(ids_arr),
        'feature_attention_mask': np.ones((1, n), dtype=np.int32),
    }


def alignment_threads(device):
    import asr_policy as policy
    base = policy.cpu_threads()
    if device is not None or base < 4:
        return base
    try:
        cores = min(policy.physical_cores(), len(policy.psutil.Process().cpu_affinity()))
    except (AttributeError, OSError, policy.psutil.Error):
        return base
    return max(base, min(8, cores // 2))


def session(device=None, *, probe_threads=None):
    import onnxruntime as ort

    for p, sig in ((GRAPH, _GRAPH_SHA), (DATA, _DATA_SHA)):
        with p.open('rb') as f:
            if hashlib.file_digest(f, 'sha256').hexdigest() != sig:
                raise ValueError('对齐权重未通过验证')
    opt = ort.SessionOptions()
    opt.log_severity_level = 3
    count = alignment_threads(device)
    if probe_threads is not None:
        count = min(count, probe_threads)
    elif device is None:
        from auto_tune import threads
        count = threads('align', count)
    opt.intra_op_num_threads = count
    opt.add_session_config_entry('session.intra_op.allow_spinning', '0')
    opt.inter_op_num_threads = 1
    providers = ['CPUExecutionProvider']
    if device is not None:
        opt.enable_mem_pattern = False
        providers.insert(0, ('DmlExecutionProvider', {'device_id': device}))
    return ort.InferenceSession(str(GRAPH), opt, providers=providers)


def decode(words, times, length: int, offset: int) -> list[list[int]]:
    if not words or len(times) != 2 * len(words):
        return []
    ts = np.array(times, dtype=np.int64)
    if np.any(ts < 0) or ts.max() > length + 240 or np.any(np.diff(ts) < -400):
        return []
    if np.sum(np.diff(ts) < 0) > max(2, len(words) // 5):
        return []
    ts = np.minimum(np.maximum.accumulate(ts), length)
    if ts[-1] <= ts[0] or (len(words) > 6 and (ts[-1] - ts[0] < len(words) * 32 or len(np.unique(ts)) < len(words) * 0.55)):
        return []
    return [[l, r, int(a) + offset, int(b) + offset] for (_, l, r), (a, b) in zip(words, ts.reshape(-1, 2))]


def align(model, raw: bytes, text: str, offset: int) -> list[list[int]]:
    if not 16000 <= len(raw) <= 1600000 or not text.strip() or len(text) > 2048:
        return []
    words, feed = inputs(raw, text)
    if not words or feed["input_ids"].shape[1] > 1536:
        return []
    output = model.run(['logits'], feed)[0]
    ts = output[0][feed['input_ids'][0] == 151705].argmax(axis=1) * 80
    length = len(raw) // 64
    result = decode(words, ts, length, offset)
    # A clipped onset can confuse repeated words. Retry once with five
    # silent frames, then validate against the original, unpadded clock.
    if result or len(raw) > 24600 * 64 or not np.any(np.diff(ts[:12]) < -400):
        return result
    _, feed = inputs(bytes(400 * 64) + raw, text)
    if feed["input_ids"].shape[1] > 1536:
        return []
    output = model.run(['logits'], feed)[0]
    ts = output[0][feed['input_ids'][0] == 151705].argmax(axis=1) * 80 - 400
    return decode(words, ts, length, offset)
