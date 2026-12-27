"""Shared low-level paths, SQLite connection factory, and atomic I/O helpers."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sqlite3
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP_VERSION = (ROOT / 'VERSION').read_text('utf-8').strip() if (ROOT / 'VERSION').is_file() else '1.0.0'
def location(key, filename, default):
    cfg = ROOT / filename
    value = os.environ.get(key) or (cfg.read_text('utf-8-sig').strip() if cfg.is_file() else '')
    if not value:
        return default
    path = Path(value).expanduser()
    if not path.is_absolute():
        raise ValueError(f'{filename} 需要绝对路径')
    return path.resolve()


DATA = location('ANCHORRAG_DATA', 'data-root.txt', ROOT)
MODELS = location('ANCHORRAG_MODELS', 'model-root.txt', DATA / 'models')
ENGINE = DATA / 'engine'
DOCS = DATA / 'Documents'
CACHE = DATA / 'Archive'
REPORTS = DATA / 'Reports'
BACKGROUND = DATA / 'Background'
DB_PATH = DATA / 'knowledge.sqlite'

CACHE.mkdir(parents=True, exist_ok=True)
DOCS.mkdir(exist_ok=True)
BACKGROUND.mkdir(exist_ok=True)

_RE_WS = re.compile(r'\s+')
_RE_NON_ALNUM = re.compile(r'[\W_]+')


def connect(
    path: Path | str = DB_PATH,
    *,
    readonly: bool = False,
    timeout: float = 60.0,
    row_factory=None,
) -> sqlite3.Connection:
    """Open a tuned SQLite connection (WAL, memory temp_store, busy_timeout)."""
    p = Path(path)
    if readonly:
        conn = sqlite3.connect(f'{p.as_uri()}?mode=ro', uri=True, timeout=timeout)
    else:
        conn = sqlite3.connect(p, timeout=timeout)
        conn.execute('pragma journal_mode=WAL')
        conn.execute('pragma synchronous=NORMAL')
    conn.execute('pragma temp_store=MEMORY')
    conn.execute('pragma cache_size=-16000')
    if row_factory is not None:
        conn.row_factory = row_factory
    return conn


@contextlib.contextmanager
def open_db(
    path: Path | str = DB_PATH,
    *,
    readonly: bool = False,
    timeout: float = 60.0,
    row_factory=None,
    commit: bool = False,
):
    """Context manager around connect() with automatic closing and optional transaction."""
    conn = connect(path, readonly=readonly, timeout=timeout, row_factory=row_factory)
    try:
        if commit and not readonly:
            with conn:
                yield conn
        else:
            yield conn
    finally:
        conn.close()


def table_exists(conn: sqlite3.Connection, name: str) -> bool:
    """Return True if a table exists in the given SQLite connection."""
    return bool(
        conn.execute(
            "select 1 from sqlite_master where type='table' and name=?",
            (name,),
        ).fetchone()
    )


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def pack_json(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False, separators=(',', ':')).encode('utf-8')


def atomic_write(path: Path, data: bytes, *, durable: bool = True) -> None:
    """Write bytes atomically with retry on transient Windows file locks."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{uuid.uuid4().hex}{path.suffix}.tmp')
    try:
        with tmp.open('xb') as stream:
            stream.write(data)
            if durable:
                stream.flush()
                os.fsync(stream.fileno())
        for attempt in range(5):
            try:
                os.replace(tmp, path)
                return
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.08)
    finally:
        tmp.unlink(missing_ok=True)


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_bytes())
    except (OSError, ValueError):
        return {} if default is None else default


def write_json(path: Path, obj, *, indent: int | None = 2) -> None:
    payload = json.dumps(obj, ensure_ascii=False, indent=indent).encode('utf-8')
    atomic_write(path, payload)


def compact_text(text: str) -> str:
    return _RE_WS.sub('', text).casefold()


def norm_alnum(text: str) -> str:
    return _RE_NON_ALNUM.sub('', text).casefold()
