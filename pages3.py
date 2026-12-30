"""Loss-aware extraction, local caches, classification and review policy."""
from __future__ import annotations

import functools
from contextlib import nullcontext
import io
import json
import os
import posixpath
import re
import uuid
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from dbcore import compact_text, pack_json, sha256_bytes
from localvision import Batch
from source import *  # noqa: F401,F403 — preserve wildcard exports for callers

store = cache / 'qwen-v1'
store.mkdir(exist_ok=True)

_BADGE_RE = re.compile(r'重点|考点|难点|回顾|了解|必掌握|熟练掌握|★|☆')
_PUA_RE = re.compile(r'[\ufffd\ue000-\uf8ff]')
_WS_RE = re.compile(r'\s+')
mathpat = re.compile(r'[≠≈≥≤∑∫∂√∞±∇∏∈∝α-ω=^]|[A-Za-z]\s*[/×*]\s*[A-Za-z]|公式|推导|定理|矩阵|电路图|如图')

_EMPTY_CUES = {'flags': [], 'badges': [], 'img_cov': 0.0, 'diag_curves': 0, 'colored_boxes': 0}
_IMAGE_CUES = {'flags': ['pure_image'], 'badges': [], 'img_cov': 1.0, 'diag_curves': 0, 'colored_boxes': 0}


def sha(data: bytes) -> str:
    return sha256_bytes(data)


def packed(obj) -> bytes:
    return pack_json(obj)


def compact(text: str) -> str:
    return compact_text(text)


def split_text(path: Path) -> list[str]:
    return _blocks(str(path), key(path))


@functools.lru_cache(10)
def _blocks(name: str, h: str) -> list[str]:
    p = Path(name)
    if p.suffix.lower() == '.docx':
        import docx

        doc = docx.Document(p)
        parts = [
            b.text if hasattr(b, 'text') else '\n'.join(' | '.join(c.text for c in r.cells) for r in b.rows)
            for b in doc.iter_inner_content()
        ]
        body = '\n'.join(parts)
    else:
        body = text(p)
    blocks = []
    offset = 0
    while len(body) - offset > 3500:
        end = offset + 3500
        pos = max(body.rfind('\n', offset + 1800, end), body.rfind('。', offset + 1800, end))
        pos = pos + 1 if pos >= 0 else end
        blocks.append(body[offset:pos])
        offset = pos
    blocks.append(body[offset:])
    return blocks


@functools.lru_cache(64)
def word_has_media(path: Path, h: str) -> bool:
    with zipfile.ZipFile(path) as zf:
        xml = zf.read('word/document.xml')
        return any(
            marker in xml
            for marker in (
                b'<w:drawing', b'<m:oMath', b'<w:pict',
                b'<w:object', b'<w:footnoteReference', b'<w:txbxContent',
            )
        )


def visual(path: Path) -> bool:
    suffix = path.suffix.lower()
    return suffix in images | {'.pptx', '.pdf'} or (suffix == '.docx' and word_has_media(path, key(path)))


def as_visual(path: Path) -> Path:
    if path.suffix.lower() != '.docx':
        return path
    dest = store / f'{key(path)}.word.pdf'
    if dest.exists():
        return dest
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    try:
        app = win32com.client.DispatchEx('Word.Application')
        old_update = None
        try:
            app.Visible = False
            app.DisplayAlerts = 0
            app.AutomationSecurity = 3
            old_update = app.Options.UpdateLinksAtOpen
            app.Options.UpdateLinksAtOpen = False
            doc = app.Documents.Open(
                str(path), ReadOnly=True, AddToRecentFiles=False, ConfirmConversions=False, Visible=False
            )
            try:
                temp = store / f'{uuid.uuid4().hex}.pdf'
                doc.ExportAsFixedFormat(str(temp), 17)
                os.replace(temp, dest)
            finally:
                doc.Close(0)
        finally:
            if old_update is not None:
                app.Options.UpdateLinksAtOpen = old_update
            app.Quit(0)
    finally:
        pythoncom.CoUninitialize()
    return dest


def length(path: Path) -> int:
    return count(as_visual(path)) if visual(path) else len(split_text(path))


def target(zf: zipfile.ZipFile, name: str, rel: str | None = None, end: str = '') -> str | None:
    folder, filename = posixpath.split(name)
    rels_path = posixpath.join(folder, '_rels', f'{filename}.rels')
    for node in ET.fromstring(zf.read(rels_path)):
        if (rel and node.get('Id') == rel) or (end and node.get('Type', '').endswith(end)):
            return posixpath.normpath(posixpath.join(folder, node.get('Target'))).lstrip('/')
    return None


@functools.lru_cache(5)
def notes(path: Path, h: str) -> list[str]:
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        doc = 'ppt/presentation.xml'
        out = []
        for slide in ET.fromstring(zf.read(doc)).findall('.//{*}sldIdLst/{*}sldId'):
            rel = next(v for k, v in slide.attrib.items() if k.endswith('}id'))
            slide_path = target(zf, doc, rel)
            rels_name = posixpath.join(posixpath.dirname(slide_path), '_rels', f'{posixpath.basename(slide_path)}.rels')
            note_path = target(zf, slide_path, end='/notesSlide') if rels_name in names else None
            words = []
            if note_path:
                for shape in ET.fromstring(zf.read(note_path)).iterfind('.//{*}sp'):
                    ph = shape.find('.//{*}ph')
                    if ph is not None and ph.get('type') in ('sldNum', 'hdr', 'ftr', 'dt', 'sldImg'):
                        continue
                    words.extend(node.text or '' for node in shape.iterfind('.//{*}t'))
            out.append(' '.join(words))
        return out


def display(path: Path, page_no: int, edge: int = 2000) -> bytes:
    return render(as_visual(path), page_no, edge)


def region_image(path: Path, page: int, region: list[float]) -> bytes:
    """Read a bounded detail from a high-resolution render. Never marks the page as reviewed."""
    import io
    import math
    from PIL import Image
    if (not isinstance(region,(tuple,list)) or len(region)!=4 or
            any(type(x) not in (int,float) or not math.isfinite(x) or not 0<=x<=1 for x in region)):
        raise ValueError('区域应为左、上、右、下四个 0 到 1 的坐标')
    left,top,right,bottom=region
    if right-left<0.005 or bottom-top<0.005:
        raise ValueError('区域过小或坐标顺序错误')
    with Image.open(io.BytesIO(display(path,page,3600))) as im:
        w,h=im.size
        piece=im.crop((int(left*w),int(top*h),math.ceil(right*w),math.ceil(bottom*h)))
        factor=min(3.,1400/max(piece.size))
        piece=piece.resize(tuple(max(1,round(x*factor)) for x in piece.size),Image.Resampling.LANCZOS)
        buf=io.BytesIO()
        piece.save(buf,format='PNG')
        return buf.getvalue()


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


def scan_cues(page, native: str | None = None) -> dict:
    """Zero-GPU heuristic visual cue scanner for slides/PDFs."""
    w, h = page.rect.width, page.rect.height
    area = max(1.0, w * h)
    txt = page.get_text('text') if native is None else native
    nonspace = len(_WS_RE.sub('', txt))
    pure_image = nonspace < 25
    pua_garble = bool(_PUA_RE.search(txt))

    img_area = 0.0
    for im in page.get_image_info():
        bb = im.get('bbox')
        if bb and len(bb) == 4 and im.get('width', 0) >= 48 and im.get('height', 0) >= 48:
            img_area += abs((bb[2] - bb[0]) * (bb[3] - bb[1]))
    figure_heavy = (img_area / area) >= 0.30

    diag_curves = 0
    colored_boxes = 0
    corner_shapes = 0
    for g in page.get_drawings():
        items = g.get('items') or []
        rr = g['rect']
        ra = rr.get_area()
        if g.get('type') == 'f' and len(items) == 1 and items[0][0] == 're' and ra > 0.95 * area:
            continue
        fill = g.get('fill')
        if fill and len(fill) >= 3:
            sat = max(fill[:3]) - min(fill[:3])
            if sat > 0.12 and area * 0.002 < ra < area * 0.60:
                if rr.y0 < h * 0.28 and rr.x0 > w * 0.65:
                    corner_shapes += 1
                elif ra > area * 0.004:
                    colored_boxes += 1
        for it in items:
            op = it[0]
            if op in ('c', 'qu'):
                diag_curves += 1
            elif op == 'l' and abs(it[1].x - it[2].x) >= 2.5 and abs(it[1].y - it[2].y) >= 2.5:
                diag_curves += 1
    vector_heavy = diag_curves >= 25 or (diag_curves >= 12 and nonspace < 150)

    badges = []
    red_spans = 0
    for bl in page.get_text('dict').get('blocks', []):
        for ln in bl.get('lines', []):
            for sp in ln.get('spans', []):
                t = sp.get('text', '').strip()
                if not t:
                    continue
                c = sp.get('color', 0)
                r, g_ch, b = (c >> 16) & 255, (c >> 8) & 255, c & 255
                bb = sp.get('bbox', [0, 0, 0, 0])
                if ((bb[1] < h * 0.25 and len(t) <= 24) or (bb[1] < h * 0.28 and bb[0] > w * 0.62)) and _BADGE_RE.search(t):
                    if t not in badges:
                        badges.append(t[:16])
                if r > 160 and r - max(g_ch, b) > 60:
                    red_spans += 1

    flags = []
    if pure_image:
        flags.append('pure_image')
    if figure_heavy:
        flags.append('figure_heavy')
    if vector_heavy:
        flags.append('vector_heavy')
    if pua_garble:
        flags.append('pua_garble')
    if badges or (corner_shapes > 0 and nonspace > 0):
        flags.append('star_icon')
    if colored_boxes >= 1 or red_spans >= 2:
        flags.append('color_highlight')
    return {
        'flags': flags,
        'badges': badges,
        'img_cov': round(img_area / area, 3),
        'diag_curves': diag_curves,
        'colored_boxes': colored_boxes,
    }


def page_cues(path: Path, page_no: int) -> dict:
    """Cached zero-GPU visual cue lookup for a single page."""
    if not visual(path):
        return dict(_EMPTY_CUES, flags=[], badges=[])
    if path.suffix.lower() in images:
        return dict(_IMAGE_CUES, flags=['pure_image'], badges=[])
    h = key(path)
    cpath = store / f'{h}-{path.suffix.lower()}-{page_no}.cues2'
    if cpath.is_file():
        try:
            return json.loads(cpath.read_bytes())
        except Exception:
            pass
    with fitz.open(pdf(as_visual(path))) as doc:
        res = scan_cues(doc[page_no - 1])
    atomic(cpath, packed(res))
    return res


def raw_cues(path: Path, page_list) -> dict[int, dict]:
    """Open PDF once to scan/load zero-GPU visual cues for a range of pages."""
    if not visual(path):
        return {pg: dict(_EMPTY_CUES, flags=[], badges=[]) for pg in page_list}
    if path.suffix.lower() in images:
        return {pg: dict(_IMAGE_CUES, flags=['pure_image'], badges=[]) for pg in page_list}
    h = key(path)
    suf = path.suffix.lower()
    out: dict[int, dict] = {}
    missing = []
    for pg in page_list:
        cpath = store / f'{h}-{suf}-{pg}.cues2'
        if cpath.is_file():
            try:
                out[pg] = json.loads(cpath.read_bytes())
                continue
            except Exception:
                pass
        missing.append(pg)
    if missing:
        with fitz.open(pdf(as_visual(path))) as doc:
            for pg in missing:
                res = scan_cues(doc[pg - 1])
                atomic(store / f'{h}-{suf}-{pg}.cues2', packed(res))
                out[pg] = res
    return out


def icon_only(cue):
    return 'star_icon' in cue.get('flags', []) and not cue.get('badges')


def filtered_cue(cue, suppress):
    if suppress and icon_only(cue):
        return dict(cue, flags=[f for f in cue['flags'] if f != 'star_icon'])
    return cue


def bulk_cues(path: Path, page_list) -> dict[int, dict]:
    out = raw_cues(path, page_list)
    if len(out) >= 6 and sum(map(icon_only, out.values())) * 2 > len(out):
        return {pg: filtered_cue(cue, True) for pg, cue in out.items()}
    return out


def _perceptual_hash(image: Image.Image) -> str:
    gray = np.asarray(image.convert('L').resize((32, 32)), dtype=np.float32)
    freq = cv2.dct(gray)[:8, :8]
    return np.packbits(freq > np.median(freq)).tobytes().hex()


def _page_hash(page) -> str:
    # Keep the original 1800px RGB samples and PIL conversion, without a PNG round trip.
    pix = render_pixmap(page, 1800)
    with Image.frombytes('RGB', (pix.width, pix.height), pix.samples) as image:
        return _perceptual_hash(image)


def _cached_page(uid: str) -> dict | None:
    if not re.fullmatch('[0-9a-f]{64}', uid):
        return None
    try:
        obj = json.loads((store / f'{uid}.base').read_bytes())
    except (FileNotFoundError, UnicodeError, json.JSONDecodeError):
        return None
    if (isinstance(obj, dict) and obj.get('uid') == uid
            and all(isinstance(obj.get(k), str) for k in ('native', 'extra', 'text', 'ph', 'error'))
            and all(isinstance(obj.get(k), bool) for k in ('visual', 'draw', 'mixed', 'bad'))):
        return obj
    return None


def index_document(path: Path):
    """One PDF handle per index pass, including converted presentations."""
    if visual(path) and path.suffix.lower() not in images:
        return fitz.open(pdf(as_visual(path)))
    return nullcontext(None)


def extract(path: Path, page_no: int, *, document=None, index_db=None) -> dict:
    import structure

    file_hash = key(path)
    if index_db is None:
        saved = structure.lookup(path, file_hash, page_no)
    else:
        row = index_db.execute('select uid from source_page where path=? and h=? and page=?',
                               (str(path), file_hash, page_no)).fetchone()
        saved = structure.evidence(index_db, row[0]) if row else None
    if saved:
        return saved
    meta = store / f'{file_hash}-{path.suffix.lower()}-{page_no}.r3'
    try:
        mapped = meta.read_text(encoding='ascii')
    except (FileNotFoundError, UnicodeError):
        mapped = ''
    if mapped and (saved := _cached_page(mapped)):
        return saved

    native = ''
    extra = ''
    mixed = draw = bad = False
    ph = ''
    is_vis = visual(path)
    is_pdf = is_vis and path.suffix.lower() not in images
    handle = fitz.open(pdf(as_visual(path))) if is_pdf and document is None else nullcontext(document)
    with handle as doc:
        if not is_vis:
            native = split_text(path)[page_no - 1]
            raw = b'text'
        elif not is_pdf:
            with Image.open(path) as im:
                rgb = ImageOps.exif_transpose(im).convert('RGBA')
                raw = sha(repr(rgb.size).encode() + rgb.tobytes()).encode()
            mixed = True
            bad = bool(_PUA_RE.search(native))
        else:
            page = doc[page_no - 1]
            native = page.get_text(sort=True)
            draw = _has_diagram(page) or bool(page.first_annot)
            mixed = _has_figure(page)
            annotations = [a.info.get('content', '') for a in page.annots()]
            extra = '\n'.join(annotations)
            if path.suffix.lower() == '.pptx':
                extra += '\n' + notes(path, file_hash)[page_no - 1]
            bad = bool(_PUA_RE.search(native))
            if mixed or draw or bad or len(native.strip()) < 20:
                raw = render_page_obj(page, 2600)
                raw += b''.join(x['digest'] for x in page.get_image_info(hashes=True))
            else:
                raw = b'pdf-text'

        uid = sha(raw + packed([native, extra, draw, mixed]))
        del raw
        if saved := _cached_page(uid):
            atomic(meta, uid.encode())
            return saved

        if is_vis and (mixed or draw or bad or not native.strip()):
            if is_pdf:
                ph = _page_hash(page)
            else:
                with Image.open(io.BytesIO(display(path, page_no, 1800))) as image:
                    ph = _perceptual_hash(image)

    value = '\n'.join(v for v in (native.strip(), extra.strip()) if v)
    obj = {
        'uid': uid,
        'visual': is_vis,
        'native': native,
        'extra': extra.strip(),
        'text': value,
        'draw': draw,
        'mixed': mixed,
        'bad': bad,
        'ph': ph,
        'error': '',
    }
    atomic(store / f'{uid}.base', packed(obj))
    atomic(meta, uid.encode())
    return obj


def needs_vision(obj: dict) -> bool:
    return bool(obj['visual'] and (obj['mixed'] or obj['draw'] or obj['bad'] or not obj['native'].strip()))


class FlatOutline(str):
    """Searchable, bounded transcription. Graph topology is not verified."""


class SplitOutline(str):
    """Regions can overlap or break formulas. Always require the original page."""


def _seam(image):
    # Prefer a whitespace gutter near the middle instead of slicing through text.
    w, h = image.size
    gray = np.asarray(image.convert('L'))
    empty = (gray < 190).sum(axis=1) <= w // 500
    center = h // 2
    cuts = [i for i in range(max(2, h*40//100), min(h-2, h*60//100))
            if empty[i-2:i+3].all()]
    if cuts:
        cut = min(cuts, key=lambda i: abs(i-center))
        return ((0, cut), (cut, h))
    return ((0, h*53//100), (h*47//100, h))


def _read_regions(data, batch, guard):
    from localvision import PROMPT_STRUCTURE
    import structure

    parts = []
    with Image.open(io.BytesIO(data)) as image:
        w, h = image.size
        for top, bottom in _seam(image):
            if guard:
                guard()
            crop = io.BytesIO()
            image.crop((0, top, w, bottom)).save(crop, format='PNG')
            import visual_recovery
            part = visual_recovery.recover(batch, crop.getvalue(), guard)
            if not part and 'qwen' not in batch.failed:
                part = batch.qwen(crop.getvalue(), {
                    'prompt': PROMPT_STRUCTURE + '这是局部截图。最多三级缩进，禁止推测截断内容。',
                    'limit': 2048,
                }, guard=guard)
            if not part:
                return None
            structure.parse(part)
            parts.append(part)
    left, right = (part.splitlines() for part in parts)
    for n in range(min(len(left),len(right)-1,8), 0, -1):
        if left[-n:] == right[:n] and len(''.join(right[:n])) >= 12:
            right = right[n:]
            break
    result = SplitOutline('\n'.join(left + right))
    structure.parse(result)
    return result


def first_pass(path: Path, page_no: int, uid: str, batch: Batch, guard=None, *, recovery=False) -> str | None:
    import structure

    outline_path = store / f'{uid}.{batch.model}.outline'
    if outline_path.is_file():
        return outline_path.read_text('utf-8')
    flat_path = outline_path.with_suffix('.flat-v1')
    if flat_path.is_file():
        return FlatOutline(flat_path.read_text('utf8'))
    split_path = outline_path.with_suffix('.regions')
    if split_path.is_file():
        return SplitOutline(split_path.read_text('utf8'))
    data = display(path, page_no, 1800)
    before = len(batch.errors)
    import visual_recovery
    retry = recovery or bool(visual_recovery.directory_rows(data))
    body = None if retry else batch.qwen(data, 'structure', guard=guard)
    if body:
        try:
            structure.parse(body)
        except ValueError as exc:
            if str(exc) != '结构层级异常':
                raise
            retry = True
    elif len(batch.errors) > before and ('长度上限' in batch.errors[-1] or 'timed out' in batch.errors[-1]):
        if 'timed out' in batch.errors[-1]:
            batch.reset_server()
        batch.failed.discard('qwen')
        batch.errors.pop()
        retry = True
    if retry:
        flat = visual_recovery.recover(batch, data, guard)
        if flat:
            structure.parse(flat)
            body = FlatOutline(flat)
            outline_path = flat_path
        else:
            if len(batch.errors) > before and ('长度上限' in batch.errors[-1] or 'timed out' in batch.errors[-1]):
                if 'timed out' in batch.errors[-1]:
                    batch.reset_server()
                batch.failed.discard('qwen')
                batch.errors.pop()
            if 'qwen' in batch.failed:
                return None
            body = _read_regions(data, batch, guard)
            outline_path = split_path
    if body:
        if guard:
            guard()
        atomic(outline_path, body.encode('utf-8'))
    return body


def classify(path: Path, page_no: int, r: dict, batch) -> dict:
    has_math = bool(mathpat.search(r['text']))
    why = []
    if needs_vision(r):
        why.append('千问结构尚未就绪，核对整页')
    if has_math and r['visual']:
        why.append('数学或图示')
    return {
        'route': 'image' if why else 'text',
        'why': why,
        'label': '',
        'review': bool(why or has_math),
    }
