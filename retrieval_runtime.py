"""Shared local inference and bounded retrieval caches. No CLI or MCP imports."""
from __future__ import annotations

from contextlib import contextmanager
import functools
import re
import sqlite3
import sys
import threading

from dbcore import ROOT, MODELS
import index_state

if str(ROOT / 'packages') not in sys.path:
    sys.path.insert(0, str(ROOT / 'packages'))

import numpy as np
import onnxruntime as ort
from tokenizers import Tokenizer

_RE_TERM_UNI = re.compile(r'[a-z0-9_]+|[\u3400-\u9fff]')
_RE_TERM_BI = re.compile(r'(?=([\u3400-\u9fff]{2}))')

_IDX_LOCK = threading.Lock()
_IDX_CACHE: dict[tuple[str, str], tuple[bytes, list, np.ndarray, object, int]] = {}
_CORPUS_BUDGET = 192 * 1024**2
_IDLE_SECONDS = 60
_idle_lock = threading.Lock()
_idle_timer = None
_active = 0


def _release_idle():
    global _idle_timer
    with _idle_lock:
        if _active or _idle_timer is not threading.current_thread():
            return
        _idle_timer = None
        with _IDX_LOCK:
            _IDX_CACHE.clear()
        # Small bounded scores and query vectors can answer repeats without model reload.
        with _model_lock:
            model.cache_clear()


@contextmanager
def session():
    """Share a process-wide idle deadline across nested searches and readers."""
    global _active, _idle_timer
    with _idle_lock:
        if _idle_timer is not None:
            _idle_timer.cancel()
            _idle_timer = None
        _active += 1
    try:
        yield
    finally:
        with _idle_lock:
            _active -= 1
            if not _active:
                _idle_timer = threading.Timer(_IDLE_SECONDS, _release_idle)
                _idle_timer.daemon = True
                _idle_timer.start()


def managed(fn):
    return session()(fn)


_model_lock = threading.Lock()


def model(name: str):
    # functools.cache alone permits concurrent misses to construct two ONNX sessions.
    with _model_lock:
        return _load_model(name)


@functools.cache
def _load_model(name: str):
    tokenizer = Tokenizer.from_file(str(MODELS / f'{name}.json'))
    tokenizer.enable_truncation(max_length=512 if name == 'rank' else 1024)
    cfg = ort.SessionOptions()
    from asr_policy import cpu_threads
    threads = cpu_threads()
    if name in ('rank', 'bge') and threads == 4:
        # Use at most half the cores, retaining the low-memory and battery limits.
        import psutil
        from asr_policy import physical_cores
        try:
            cores = min(physical_cores(), len(psutil.Process().cpu_affinity()))
            threads = max(threads, min(8, cores // 2))
        except (AttributeError, OSError, psutil.Error):
            pass
    from auto_tune import threads as calibrated_threads
    cfg.intra_op_num_threads = calibrated_threads(name, threads)
    cfg.inter_op_num_threads = 1
    cfg.add_session_config_entry('session.intra_op.allow_spinning', '0')
    session = ort.InferenceSession(
        str(MODELS / f'{name}.onnx'),
        cfg,
        providers=['CPUExecutionProvider'],
    )
    return tokenizer, session


model.cache_clear = _load_model.cache_clear
model.cache_info = _load_model.cache_info


def encode(text: str, name: str = 'bge', pair: str | None = None):
    tokenizer, session = model(name)
    ids = np.array([tokenizer.encode(text, pair).ids], dtype=np.int64)
    return session.run(None, {'input_ids': ids, 'attention_mask': np.ones_like(ids)})[0]


def rank_batch(q, texts, size=4):
    """Group similar lengths, mask padding and restore input order."""
    tokenizer, session = model('rank')
    ids = [tokenizer.encode(q, t).ids for t in texts]
    order = sorted(range(len(ids)), key=lambda i: len(ids[i]))
    scores = [0.0] * len(ids)
    for start in range(0, len(ids), size):
        group = order[start:start+size]
        x = np.full((len(group), len(ids[group[-1]])), tokenizer.token_to_id('<pad>'), dtype=np.int64)
        mask = np.zeros_like(x)
        for row, i in enumerate(group):
            x[row,:len(ids[i])] = ids[i]
            mask[row,:len(ids[i])] = 1
        values = session.run(None, {'input_ids': x, 'attention_mask': mask})[0].reshape(-1)
        if len(values)!=len(group) or not np.isfinite(values).all():
            raise ValueError('重排输出无效')
        for i, v in zip(group,values):
            scores[i] = float(v)
    return scores


def vector(text: str) -> np.ndarray:
    vec = encode(text)[0, 0]
    return vec / max(float(np.linalg.norm(vec)), 1e-10)


# Cache pure model outputs only. Always re-evaluate references, policy and notes.
@functools.lru_cache(maxsize=128)
def query_vector(q):
    return vector(q)


@functools.lru_cache(maxsize=2048)
def score(q, text):
    return float(encode(q, 'rank', text).flat[0])


@functools.lru_cache(maxsize=128)
def batch_scores(q, texts):
    # Padding can affect scores, so the complete ordered batch is the cache key.
    return tuple(rank_batch(q, texts))


def terms(text: str) -> list[str]:
    return _RE_TERM_UNI.findall(text.lower()) + _RE_TERM_BI.findall(text)


def cached_corpus(db: sqlite3.Connection, kind: str, scope_key: str, sql: str):
    """Cache decoded embedding matrix and BM25Plus index per (kind, scope), keyed by the committed corpus generation."""
    from rank_bm25 import BM25Plus

    ver = index_state.generation(db) if scope_key is not None else None
    cache_key = (kind, scope_key)
    with _IDX_LOCK:
        cached = _IDX_CACHE.pop(cache_key, None)
        if ver and cached and cached[0] == ver:
            _IDX_CACHE[cache_key] = cached
            return cached[1], cached[2], cached[3]

    rows = db.execute(sql).fetchall()
    if not rows:
        return [], None, None
    matrix = np.frombuffer(b''.join(r[2] for r in rows), dtype=np.float32).reshape(len(rows), -1)
    # The matrix owns the vector bytes. Keep the row shape without retaining SQL blobs.
    rows = [(idx, body, None) for idx, body, _ in rows]
    pool = {}
    corpus = [[pool.setdefault(t, t) for t in terms(body)] or [''] for _, body, _ in rows]
    bm25 = BM25Plus(corpus, delta=0)
    # Estimate retained payload, counting shared token strings once per corpus.
    size = (matrix.nbytes + sys.getsizeof(rows) + sys.getsizeof(bm25.idf)
            + sum(sys.getsizeof(t) + 24 for t in pool)
            + sum(sys.getsizeof(d) for d in bm25.doc_freqs)
            + sum(sys.getsizeof(i) + sys.getsizeof(body) + 112 for i, body, _ in rows))
    if ver and size <= _CORPUS_BUDGET:
        with _IDX_LOCK:
            _IDX_CACHE.pop(cache_key, None)
            while _IDX_CACHE and (len(_IDX_CACHE) >= 12 or
                                  sum(entry[4] for entry in _IDX_CACHE.values()) + size > _CORPUS_BUDGET):
                _IDX_CACHE.pop(next(iter(_IDX_CACHE)))
            _IDX_CACHE[cache_key] = (ver, rows, matrix, bm25, size)
    return rows, matrix, bm25
