"""Document file discovery, hashing, conversion, and page rendering."""
from __future__ import annotations

import contextlib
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
from document_paths import MEDIA, allowed, discover, images, natural
import file_identity
from file_identity import change_time, digest, fingerprint_session, missing

root = ROOT
docs = DOCS
cache = CACHE

def files(folder: Path | None = None) -> list[Path]:
    return discover(docs, folder, ())[0]


def inventory():
    """One complete snapshot for document indexing and media reconciliation."""
    return discover(docs, None, MEDIA)


def revision(path):
    st = path.stat()
    return st.st_mtime_ns, st.st_size, st.st_dev, st.st_ino, change_time(path, st)


def key(path: Path) -> str:
    stamp = revision(path)
    # Two same-size writes can share one Windows timestamp tick. Small files
    # already bypass the disk cache; do not let the process LRU hide an edit.
    if not stamp[-1] or stamp[1] < file_identity.MIN_PERSIST:
        return _verified_digest(path, stamp)
    return cached_key(path, *stamp)


def _verified_digest(path, stamp):
    value = digest(path)
    if revision(path) != stamp:
        raise OSError('读取期间原件已变化，请重试')
    return value


def _local_identity(path, stamp, stack):
    return file_identity.local_identity(path, stamp, stack, revision)


@functools.lru_cache(32768)
def cached_key(path: Path, *stamp) -> str:
    return file_identity.lookup(path, stamp, docs=docs, cache=cache, revision=revision,
                                verify=_verified_digest, identity=_local_identity)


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
