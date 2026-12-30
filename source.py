"""Document file discovery, hashing, conversion, and page rendering."""
from __future__ import annotations

import contextlib
import contextvars
import functools
import hashlib
import io
import json
import os
import re
import sqlite3
import stat
import uuid
from pathlib import Path

import pymupdf as fitz
from PIL import Image, ImageOps

from dbcore import CACHE, DOCS, DATA as ROOT, atomic_write

root = ROOT
docs = DOCS
cache = CACHE

images = {'.jpg', '.jpeg', '.png', '.webp', '.bmp'}
allowed = images | {'.pdf', '.pptx', '.docx', '.md', '.txt'}

_RE_DIGITS = re.compile(r'(\d+)')


def natural(value) -> list:
    return [int(part) if part.isdigit() else part.lower() for part in _RE_DIGITS.split(str(value))]


def files(folder: Path | None = None) -> list[Path]:
    return _discover(folder, ())[0]


def inventory():
    """One complete snapshot for document indexing and media reconciliation."""
    from media_v1 import MEDIA
    return _discover(None, MEDIA)


def _discover(folder, media_types):
    if not docs.is_dir():
        if media_types:
            raise OSError('资料目录不可用，暂停同步')
        return [], []
    docs_resolved = docs.resolve()
    found, media = [], []
    # Only traverse the requested course. Preserve paths relative to the library.
    root = docs if folder is None else docs / folder.resolve().relative_to(docs_resolved)

    def fail(error):
        raise error

    # rglob suppresses scandir errors. Never reconcile an incomplete full snapshot.
    if media_types:
        entries = (base / name for base, _, names in root.walk(on_error=fail) for name in names)
    else:
        entries = (root,) if root != docs and root.is_file() else root.rglob('*')
    for p in entries:
        suffix = p.suffix.lower()
        if p.name.startswith('~$') or (suffix not in allowed and suffix not in media_types):
            continue
        rel = p.relative_to(docs)
        if rel.parts[0].casefold() == '00_自动归类':
            continue
        regular = stat.S_ISREG(p.stat().st_mode) if media_types else p.is_file()
        if regular and p.resolve().is_relative_to(docs_resolved):
            (media if suffix in media_types else found).append(p)
    found.sort(key=natural)
    return found, media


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


def revision(path):
    st = path.stat()
    return st.st_mtime_ns, st.st_size, st.st_dev, st.st_ino, change_time(path, st)


def key(path: Path) -> str:
    stamp = revision(path)
    if not stamp[-1]:
        return _verified_digest(path, stamp)
    return cached_key(path, *stamp)


_fingerprints = contextvars.ContextVar('fingerprints', default=None)
_MIN_PERSIST = 64 * 1024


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
        if state.get('db') is not None:
            with contextlib.suppress(sqlite3.Error):
                state['db'].close()


def _fingerprint_db():
    state = _fingerprints.get()
    if 'db' not in state:
        state['db'] = None
        db = sqlite3.connect(cache / 'fingerprints-v1.sqlite', timeout=0.05, isolation_level=None)
        try:
            db.execute('pragma trusted_schema=off')
            db.execute('pragma journal_mode=wal')
            db.execute('pragma synchronous=normal')
            db.execute('create table if not exists fingerprint(path_id blob primary key, version blob, digest text, check_sum blob)')
        except sqlite3.Error:
            db.close()
            raise
        state['db'] = db
    return state['db']


def _local_identity(path, stamp, stack):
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


def _verified_digest(path, stamp):
    value = digest(path)
    if revision(path) != stamp:
        raise OSError('读取期间原件已变化，请重试')
    return value


@functools.lru_cache(32768)
def cached_key(path: Path, *stamp) -> str:
    # For tiny files a sequential read is cheaper than a second metadata probe.
    if (os.name != 'nt' or stamp[1] < _MIN_PERSIST or not all(stamp[2:])
            or not path.is_relative_to(docs) or '..' in path.parts):
        return _verified_digest(path, stamp)
    with fingerprint_session(), contextlib.ExitStack() as guard:
        volume = _local_identity(path, stamp, guard)
        if not volume:
            guard.close()
            return _verified_digest(path, stamp)
        path_id = hashlib.sha256(os.fsencode(path)).digest()
        version = hashlib.sha256(repr((volume, stamp)).encode()).digest()

        def checksum(value):
            return hashlib.sha256(path_id + version + value.encode()).digest()

        try:
            db = _fingerprint_db()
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
        value = _verified_digest(path, stamp)
        if db is not None:
            with contextlib.suppress(sqlite3.Error):
                db.execute('insert or replace into fingerprint values(?,?,?,?)',
                           (path_id, version, value, checksum(value)))
        return value


def atomic(path: Path, data: bytes) -> None:
    atomic_write(path, data, durable=not path.is_relative_to(cache))


def pdf(path: Path) -> Path:
    """Convert .pptx to a cached PDF via PowerPoint COM; return other paths unchanged."""
    if path.suffix.lower() != '.pptx':
        return path
    target = cache / f'{key(path)}.pdf'
    if not target.exists():
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        try:
            app = win32com.client.Dispatch('PowerPoint.Application')
            pres = app.Presentations.Open(str(path), ReadOnly=True, WithWindow=False)
            try:
                tmp = cache / f'{uuid.uuid4().hex}.pdf'
                pres.ExportAsFixedFormat(str(tmp), 2, PrintHiddenSlides=-1, PrintRange=None)
                with fitz.open(tmp) as doc:
                    if len(doc) != pres.Slides.Count:
                        tmp.unlink(missing_ok=True)
                        raise ValueError('幻灯片数量不符，请手动导出含隐藏页的 PDF')
                os.replace(tmp, target)
            finally:
                pres.Close()
        finally:
            pythoncom.CoUninitialize()
    return target


def text(path: Path) -> str:
    if path.suffix.lower() == '.docx':
        import docx

        doc = docx.Document(path)
        lines = [p.text for p in doc.paragraphs]
        lines.extend(
            ' '.join(cell.text for cell in row.cells)
            for table in doc.tables
            for row in table.rows
        )
        return '\n'.join(lines)
    try:
        return path.read_text('utf-8-sig')
    except UnicodeError:
        return path.read_text('gb18030')


def count(path: Path) -> int:
    suffix = path.suffix.lower()
    if suffix in images:
        return 1
    if suffix in ('.pptx', '.pdf'):
        with fitz.open(pdf(path)) as doc:
            return len(doc)
    return max(1, (len(text(path)) + 3499) // 3500)


def render_pixmap(page, size: int):
    """Use identical scaling for PNG evidence and in-memory page fingerprints."""
    scale = size / max(page.rect.width, page.rect.height)
    return page.get_pixmap(matrix=fitz.Matrix(scale, scale))


def render_page_obj(page, size: int = 1800) -> bytes:
    """Render an already-opened PyMuPDF page object to PNG bytes."""
    return render_pixmap(page, size).tobytes('png')


def render(path: Path, page_no: int, size: int = 1800) -> bytes:
    if path.suffix.lower() in images:
        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im).convert('RGB')
            im.thumbnail((size, size))
            buf = io.BytesIO()
            im.save(buf, 'PNG')
            return buf.getvalue()
    with fitz.open(pdf(path)) as doc:
        return render_page_obj(doc[page_no - 1], size)


def read(path: Path, page_no: int) -> dict:
    import pages3
    import structure

    obj = pages3.extract(path, page_no)
    detail = structure.get_details(path, key(path), page_no) if obj['visual'] else None
    return {
        'text': obj['text'],
        'kind': 'visual' if obj['visual'] else 'text block',
        'local_outline': (detail or {}).get('body', ''),
    }


def pages(path: Path):
    for i in range(1, count(path) + 1):
        yield i, read(path, i)['text']
