"""Bounded evidence records from an existing AnchorRAG plan, never another course."""
from dataclasses import dataclass
import json



@dataclass
class Evidence:
    text: str
    loc: dict
    visual: bool = False


def chunks(text, loc, visual=False):
    # Keep conditions and the following conclusion together.
    text = (text or '').strip()
    if not text:
        if visual:
            yield Evidence('', loc, True)
        return
    start = 0
    while start < len(text):
        end = min(start + 560, len(text))
        if end < len(text):
            sep = max(text.rfind(c, start+320, end) for c in '。；\n')
            if sep >= 0:
                end = sep+1
        yield Evidence(text[start:end], dict(loc, offset=start), visual)
        if end == len(text):
            break
        start = end-64


def _document(c, path, page, n, *, card=None, force_image=False):
    import library3 as lib
    loc = dict(file=str(path.relative_to(lib.docs)), page=page, unit=n)
    info = lib.extract(path, page, index_db=c)
    native = info.get('text', '')
    visual = bool(info.get('visual') and (force_image or info.get('mixed') or info.get('draw')
                                        or info.get('bad') or not native.strip()))
    if native.strip() and not info.get('bad'):
        yield from chunks(native, dict(loc, basis='page_text'), visual)
    v = lib.structure.details(c, info['uid'])
    if v and v.get('body') and v['body'] != native:
        yield from chunks(v['body'], dict(loc, basis='transcription'), True)
    elif visual and (not native.strip() or info.get('bad')):
        yield Evidence('', dict(loc, basis='image'), True)
    if card:
        obj = json.loads(card)
        points = '\n'.join(obj.get('points', []))
        if points.strip() and points not in native:
            yield from chunks(points, dict(loc, basis='card'), visual)


def _media(rows, name, n):
    for a, b, src, raw, clean, flag, _ in rows:
        loc = dict(file=name, unit=n, start_ms=a, end_ms=b, basis=src)
        if flag:
            loc['warning'] = str(flag)[:100]
        yield from chunks(raw or clean, loc, src == 'frame')


def collect(plan):
    import library3 as lib
    import page_reader
    cache = {}
    with lib.db() as c:
        if plan['mode'] == 'lite':
            offset = 0
            for path in page_reader.targets_for((lib.docs / plan['target']).resolve()):
                length = lib.length(path)
                for pg in range(max(1, plan['start_page']-offset), min(length, plan['end_page']-offset)+1):
                    yield from _document(c, path, pg, offset+pg)
                offset += length
        else:
            for row in c.execute('select * from unit where j=? order by n', (plan['job'],)):
                path = lib.source_path(row)
                if row['route'] == 'media':
                    clip = lib.course5.clip(c, row, cache)
                    yield from _media(clip['rows'], row['name'], row['n'])
                else:
                    yield from _document(c, path, row['page'], row['n'],
                                         card=row['card'], force_image=row['route']=='image')


def picture(loc):
    import library3 as lib
    path = (lib.docs / loc['file']).resolve()
    if not path.is_relative_to(lib.docs.resolve()):
        raise ValueError('资料范围变化')
    if 'start_ms' in loc:
        import media_v1
        import video3
        track = media_v1.probe(path)['video'][0]['index']
        return video3.displayed_frame(path, track, loc['start_ms'])
    return lib.display(path, loc['page'], edge=1440)
