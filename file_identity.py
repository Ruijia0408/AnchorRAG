"""Content identity and operation-scoped disposable fingerprint store."""
import contextlib
import contextvars
import hashlib
import os
from pathlib import Path
import re
import sqlite3


def digest(path: Path) -> str:
    with path.open('rb') as fh:
        return hashlib.file_digest(fh, 'sha256').hexdigest()


def missing(path):
    """Access denied, a busy drive or a disconnected share is not a confirmed removal."""
    try:
        path.stat()
    except FileNotFoundError:
        return True
    except OSError:
        pass
    return False


def change_time(path, st):
    """NTFS ChangeTime survives a restored last-write timestamp; Windows ctime is creation."""
    if os.name != 'nt':
        return st.st_ctime_ns
    import ctypes
    import win32file
    # Request metadata only and allow existing readers, writers and renames.
    share = win32file.FILE_SHARE_READ | win32file.FILE_SHARE_WRITE | win32file.FILE_SHARE_DELETE
    try:
        handle = win32file.CreateFile(str(path), 0, share, None, win32file.OPEN_EXISTING,
                                      win32file.FILE_FLAG_BACKUP_SEMANTICS, None)
    except win32file.error:
        return None
    try:
        basic = (ctypes.c_longlong * 5)()
        get_info = ctypes.windll.kernel32.GetFileInformationByHandleEx
        if get_info(ctypes.c_void_p(int(handle)), 0, basic, ctypes.sizeof(basic)):
            return basic[3]
    finally:
        handle.Close()
    return None


_fingerprints = contextvars.ContextVar('fingerprints', default=None)
MIN_PERSIST = 64 * 1024


@contextlib.contextmanager
def fingerprint_session():
    """Lazily share one disposable SQLite connection per synchronous operation."""
    if _fingerprints.get() is not None:
        yield
        return
    state = {}
    token = _fingerprints.set(state)
    try:
        yield
    finally:
        _fingerprints.reset(token)
        for db in state.values():
            if db is not None:
                with contextlib.suppress(sqlite3.Error):
                    db.close()


def _fingerprint_db(cache):
    state = _fingerprints.get()
    if cache not in state:
        state[cache] = None
        db = sqlite3.connect(cache / 'fingerprints-v1.sqlite', timeout=0.05, isolation_level=None)
        try:
            db.execute('pragma trusted_schema=off')
            db.execute('pragma journal_mode=wal')
            db.execute('pragma synchronous=normal')
            db.execute('create table if not exists fingerprint(path_id blob primary key, version blob, digest text, check_sum blob)')
        except sqlite3.Error:
            db.close()
            raise
        state[cache] = db
    return state[cache]


def local_identity(path, stamp, stack, revision):
    """Only trust a stable file on a fixed NTFS volume, with no active writer."""
    import ctypes
    import win32file
    try:
        handle = win32file.CreateFile(str(path), win32file.GENERIC_READ, win32file.FILE_SHARE_READ,
                                      None, win32file.OPEN_EXISTING, 0, None)
        stack.callback(handle.Close)
        final = win32file.GetFinalPathNameByHandle(handle, 0).removeprefix('\\\\?\\')
        if os.path.normcase(final) != os.path.normcase(str(path)):
            return None
        if win32file.GetDriveType(path.anchor) != win32file.DRIVE_FIXED:
            return None
        fs = ctypes.create_unicode_buffer(32)
        if not ctypes.windll.kernel32.GetVolumeInformationByHandleW(
                ctypes.c_void_p(int(handle)), None, 0, None, None, None, fs, len(fs)) or fs.value != 'NTFS':
            return None
        info = win32file.GetFileInformationByHandle(handle)
        if ((info[8] << 32) | info[9]) != stamp[3] or revision(path) != stamp:
            return None
        return info[4]
    except (OSError, win32file.error):
        return None


def lookup(path, stamp, *, docs, cache, revision, verify, identity):
    """Only reuse a persisted digest after validating the file under a read handle."""
    # For tiny files a sequential read is cheaper than a second metadata probe.
    if (os.name != 'nt' or stamp[1] < MIN_PERSIST or not all(stamp[2:])
            or not path.is_relative_to(docs) or '..' in path.parts):
        return verify(path, stamp)
    with fingerprint_session(), contextlib.ExitStack() as guard:
        volume = identity(path, stamp, guard)
        if not volume:
            guard.close()
            return verify(path, stamp)
        path_id = hashlib.sha256(os.fsencode(path)).digest()
        version = hashlib.sha256(repr((volume, stamp)).encode()).digest()

        def checksum(value):
            return hashlib.sha256(path_id + version + value.encode()).digest()

        try:
            db = _fingerprint_db(cache)
            if db is not None:
                row = db.execute('select digest,check_sum from fingerprint where path_id=? and version=?',
                                 (path_id, version)).fetchone()
                if (row and isinstance(row[0], str) and re.fullmatch('[0-9a-f]{64}', row[0])
                        and checksum(row[0]) == row[1] and revision(path) == stamp):
                    return row[0]
        except sqlite3.Error:
            db = None
        # Don't hold a deny-write handle across a potentially long content read.
        guard.close()
        value = verify(path, stamp)
        if db is not None:
            with contextlib.suppress(sqlite3.Error):
                db.execute('insert or replace into fingerprint values(?,?,?,?)',
                           (path_id, version, value, checksum(value)))
        return value
