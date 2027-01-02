"""Page readers independent of SQLite, cache layout and inference."""
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
import re
from typing import Callable

from PIL import Image, ImageOps

from dbcore import pack_json, sha256_bytes

_PUA_RE = re.compile(r'[\ufffd\ue000-\uf8ff]')


@dataclass(frozen=True)
class PageContent:
    uid: str
    native: str
    extra: str = ''
    draw: bool = False
    mixed: bool = False
    bad: bool = False

    @classmethod
    def build(cls, raw, native, extra='', draw=False, mixed=False, bad=False):
        # Stored page ids predate the reader abstraction. Preserve byte order and whitespace.
        uid = sha256_bytes(raw + pack_json([native, extra, draw, mixed]))
        return cls(uid, native, extra.strip(), draw, mixed, bad)

    def record(self, visual, ph):
        text = '\n'.join(v for v in (self.native.strip(), self.extra) if v)
        return dict(uid=self.uid, visual=visual, native=self.native, extra=self.extra,
                    text=text, draw=self.draw, mixed=self.mixed, bad=self.bad, ph=ph, error='')


@dataclass(frozen=True)
class TextReader:
    path: Path
    split: Callable
    visual = False
    fingerprint = None
    image = None

    def length(self):
        return len(self.split(self.path))

    def open(self):
        return nullcontext(None)

    def read(self, number, document):
        return PageContent.build(b'text', self.split(self.path)[number - 1])


@dataclass(frozen=True)
class ImageReader:
    path: Path
    image: Callable
    fingerprint: Callable
    visual = True

    def length(self):
        return 1

    def open(self):
        return nullcontext(None)

    def read(self, number, document):
        with Image.open(self.path) as im:
            rgb = ImageOps.exif_transpose(im).convert('RGBA')
            raw = sha256_bytes(repr(rgb.size).encode() + rgb.tobytes()).encode()
        return PageContent.build(raw, '', mixed=True)


@dataclass(frozen=True)
class PdfReader:
    opener: Callable
    render: Callable
    fingerprint: Callable
    notes: Callable | None = None
    visual = True

    def length(self):
        with self.open() as doc:
            return len(doc)

    def image(self, number, edge):
        with self.open() as doc:
            return self.render(doc[number - 1], edge)

    def open(self):
        return self.opener()

    def read(self, number, document):
        page = document[number - 1]
        native = page.get_text(sort=True)
        draw = _has_diagram(page) or bool(page.first_annot)
        mixed = _has_figure(page)
        extra = '\n'.join(a.info.get('content', '') for a in page.annots())
        if self.notes:
            extra += '\n' + self.notes(number)
        bad = bool(_PUA_RE.search(native))
        if mixed or draw or bad or len(native.strip()) < 20:
            raw = self.render(page, 2600)
            raw += b''.join(x['digest'] for x in page.get_image_info(hashes=True))
        else:
            raw = b'pdf-text'
        return PageContent.build(raw, native, extra, draw, mixed, bad)


def _has_diagram(page) -> bool:
    """Distinguish real vector diagrams/curves from ordinary rules, borders, callout boxes and table lines."""
    area = max(1.0, page.rect.get_area())
    complex_ops = 0
    rects = 0
    for g in page.get_drawings():
        items = g.get('items') or []
        if g.get('type') == 'f' and len(items) == 1 and items[0][0] == 're' and g['rect'].get_area() > 0.95 * area:
            continue
        for it in items:
            op = it[0]
            if op in ('c', 'qu'):
                complex_ops += 1
            elif op == 'l':
                p1, p2 = it[1], it[2]
                if abs(p1.x - p2.x) >= 2.5 and abs(p1.y - p2.y) >= 2.5:
                    complex_ops += 1
            elif op == 're':
                rects += 1
        if complex_ops >= 4:
            return True
    return rects >= 45


def _has_figure(page) -> bool:
    """Ignore tiny 1px spacers/decorative icons; flag genuine embedded figures."""
    area = max(1.0, page.rect.get_area())
    for img in page.get_image_info():
        w, h = img.get('width', 0), img.get('height', 0)
        bbox = img.get('bbox')
        box_area = abs((bbox[2] - bbox[0]) * (bbox[3] - bbox[1])) if bbox and len(bbox) == 4 else w * h
        if w >= 48 and h >= 48 and box_area >= 0.006 * area:
            return True
    return False
