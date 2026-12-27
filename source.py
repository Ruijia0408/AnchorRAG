"""Document file discovery, hashing, conversion, and page rendering."""
from __future__ import annotations

import functools
import hashlib
import io
import json
import os
import re
import sqlite3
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
    if not docs.is_dir():
        return []
    docs_resolved = docs.resolve()
    found = []
    # Only traverse the requested course. Preserve paths relative to the library.
    root = docs if folder is None else docs / folder.resolve().relative_to(docs_resolved)
    entries = (root,) if root != docs and root.is_file() else root.rglob('*')
    for p in entries:
        if p.name.startswith('~$') or p.suffix.lower() not in allowed or not p.is_file():
            continue
        rel = p.relative_to(docs)
        if rel.parts[0].casefold() == '00_自动归类':
            continue
        if p.resolve().is_relative_to(docs_resolved):
            found.append(p)
    found.sort(key=natural)
    return found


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
        return digest(path)
    return cached_key(path, *stamp)


@functools.lru_cache(32768)
def cached_key(path: Path, *stamp) -> str:
    value = digest(path)
    if revision(path) != stamp:
        raise OSError('读取期间原件已变化，请重试')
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


def render_page_obj(page, size: int = 1800) -> bytes:
    """Render an already-opened PyMuPDF page object to PNG bytes."""
    scale = size / max(page.rect.width, page.rect.height)
    return page.get_pixmap(matrix=fitz.Matrix(scale, scale)).tobytes('png')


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
