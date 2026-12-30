"""Continuous and sparse page reads. Keep mutable evidence out of the cue cache."""
from bisect import bisect_left
import collections
from threading import Lock

from dbcore import table_exists
import catalog
import lite_risk
import pages3
from pages3 import extract, length, packed
import policy
import rounds
from source import docs, files, key
import structure
import visual_cache


# Bound memory across documents and revisions. A window never owns a DB connection.
_MAX_PAGES = 4096
_windows = collections.OrderedDict()
_lock = Lock()


class CueWindow:
    """A prefix count preserves bulk_cues' majority rule on each requested subrange."""

    def __init__(self, path, first, last):
        self.first, self.last = first, last
        self.raw = pages3.raw_cues(path, range(first, last+1))
        self.prefix = [0]
        for pg in range(first, last+1):
            self.prefix.append(self.prefix[-1] + int(pages3.icon_only(self.raw[pg])))

    def suppress(self, first, last):
        size = last - first + 1
        icons = self.prefix[last-self.first+1] - self.prefix[first-self.first]
        return size >= 6 and icons * 2 > size

    def get(self, pg, suppress):
        cue = pages3.filtered_cue(self.raw[pg], suppress)
        return dict(cue, flags=list(cue['flags']), badges=list(cue['badges']))


def cue_window(path, digest, first, last):
    cache_key = (path, digest)
    with _lock:
        found = _windows.get(cache_key)
        if found and found.first <= first and last <= found.last:
            _windows.move_to_end(cache_key)
            return found
    window = CueWindow(path, first, last)
    if len(window.raw) <= _MAX_PAGES:
        with _lock:
            _windows[cache_key] = window
            _windows.move_to_end(cache_key)
            while len(_windows) > 32 or sum(len(w.raw) for w in _windows.values()) > _MAX_PAGES:
                _windows.popitem(last=False)
    return window


def targets_for(path):
    return [path] if path.is_file() else [p for p in files() if p.is_relative_to(path)]


class Inventory:
    """Map a 1-based global index to a document without materializing every page."""

    def __init__(self, targets):
        self.ends = []
        self.sources = []
        self.total = 0
        for path in targets:
            digest = key(path)
            size = length(path)
            if size:
                self.sources.append((path, catalog.rel(path), digest, self.total))
                self.total += size
                self.ends.append(self.total)

    def locate(self, index):
        if index < 1 or index > self.total:
            raise ValueError('页码超出范围')
        pos = bisect_left(self.ends, index)
        return self.sources[pos], self.ends[pos]


def collapse_ranges(seq: list[int]) -> list[list[int]]:
    out: list[list[int]] = []
    for n in seq:
        if out and out[-1][1] + 1 == n:
            out[-1][1] = n
        else:
            out.append([n, n])
    return out


def read(target, start_page=1, end_page=0, limit_chars=28000, plan_only=False,
                plan_id='', *, db, bulk_cues, receipts=None, selected=None):
    """Internal sparse verification shares one file inventory and one database connection."""
    if start_page < 1 or (end_page and end_page < start_page):
        raise ValueError('页码范围无效')
    limit_chars = max(2000, min(limit_chars, 48000))
    base = docs.resolve()
    tpath = (base / target).resolve()
    if not tpath.is_relative_to(base) or not tpath.exists():
        raise ValueError('target 不存在或越界')
    catalog.boundaries(target)
    targets = targets_for(tpath)
    if not targets:
        raise ValueError('指定范围内无可读文件')

    inventory = Inventory(targets)
    total = inventory.total
    hi = min(end_page, total) if end_page else total
    if plan_id:
        start_page, hi = receipts.bounds(plan_id, tpath, start_page, hi, inventory.sources)
    if start_page > total:
        return {
            'target': target, 'total_pages': total, 'returned': 0, 'next_page': None,
            'risk_pages': [], 'image_pages': [], 'badge_pages': {}, 'pages': [],
        }

    pages_by_file = collections.defaultdict(list)
    indices = range(start_page, hi + 1) if selected is None else selected
    if selected is not None:
        for idx in selected:
            (path, _, _, offset), _ = inventory.locate(idx)
            pages_by_file[path].append(idx - offset)
        cues_map = {p: bulk_cues(p, pgs) for p, pgs in pages_by_file.items()}

    current = None
    plan = collections.defaultdict(list)
    items = []
    chars = 0
    next_page = None
    risk_pages = []
    badge_pages: dict[str, list[str]] = {}
    pending = []
    single_file = len(targets) == 1

    with db() as c:
        visual_cache.schema(c)
        has_sp = table_exists(c, 'source_page')
        for idx in indices:
            (p, rel, h, offset), end = inventory.locate(idx)
            pg = idx - offset
            if selected is not None:
                cue = cues_map[p][pg]
            else:
                if current != p:
                    current = p
                    pages_by_file[p] = None
                    last = min(hi, end) - offset
                    window = cue_window(p, h, pg, last)
                    suppress = window.suppress(pg, last)
                cue = window.get(pg, suppress)
            flags = list(cue.get('flags', []))
            badges = list(cue.get('badges', []))
            row = c.execute(
                'select uid,visual from source_page where path=? and h=? and page=?',
                (str(p), h, pg),
            ).fetchone() if has_sp else None

            obj = structure.evidence(c, row[0]) if row else extract(p, pg)
            uid = obj['uid']
            v, chk = rounds.preferred(c, uid)
            dec = policy.decide(c, p, pg, obj, v, chk, cue)
            text = (v or {}).get('body') or obj['text']
            level, hint = lite_risk.grade(c, uid, text, flags, dec)

            ink = []
            check = None
            if dec['action'] in ('image', 'local') or level == 'R2':
                if v and v['body']:
                    ink = rounds.tags(c, uid, v)
                details = lite_risk.issues(c, uid) if chk else []
                check = visual_cache.observe(c, p, h, pg, uid, text, level, hint, flags, badges, ink, obj.get('extra'), [dec, chk, details], plan_only or selected is not None)
            resolved = bool(check and check['state'] == 'resolved')

            if plan_only:
                if resolved:
                    plan['reused'].append(idx)
                if level == 'R3' and obj['visual'] and not resolved:
                    plan['R3'].append(idx)
                plan[dec['action']].append(idx)
                continue

            if dec['action'] != 'image' and v and v['body'] and not ink:
                ink = rounds.tags(c, uid, v)
            risk = dec['reason'] if dec['action'] == 'image' else ''
            entry: dict = {'page': pg, 'text': text} if single_file else {'idx': idx, 'file': rel, 'page': pg, 'text': text}
            if dec.get('formula_level'):
                entry['formula_level'] = dec['formula_level']
                if not obj['visual'] and dec['formula_level'] in ('R2', 'R3'):
                    entry['text_only_formula'] = True
                if level == 'R2':
                    entry['level'] = level
            if risk:
                entry.update(risk=hint, level=level)
            if check:
                entry['visual_check'] = check
            if badges:
                entry['badges'] = badges
            if flags and (risk or 'color_highlight' in flags or 'star_icon' in flags):
                entry['cues'] = flags
            if ink:
                entry['colors'] = ink
            entry['basis'] = dec['basis']
            if dec['action'] == 'local':
                entry.update(pending_local=True, level='pending')
            if obj.get('extra') and obj['extra'] not in text:
                entry['notes'] = obj['extra']

            if selected is not None:
                items.append(entry)
                continue
            if plan_id:
                from adaptive_summary import topic, key_points
                points = key_points(text)
                if points:
                    entry['checklist'] = points
                hint = topic(text)
                if hint:
                    entry['topic'] = hint
            cost = len(packed(entry).decode('utf-8'))
            if items and chars + cost > limit_chars:
                next_page = idx
                break
            if plan_id:
                receipts.record(c, plan_id, idx, entry)
            items.append(entry)
            chars += cost
            ref_key = pg if single_file else idx
            if dec['action'] == 'local':
                pending.append(ref_key)
            if risk:
                risk_pages.append(ref_key)
            if badges:
                badge_pages[str(ref_key)] = badges

    if selected is not None:
        return {'pages': items}
    if plan_only:
        return {
            'target': target, 'total_pages': total, 'plan_only': True, 'returned': 0,
            'inspected': [start_page, hi],
            **({'files': [catalog.rel(p) for p in pages_by_file]} if tpath.is_dir() else {}),
            'counts': {k: len(plan[k]) for k in ('local', 'image', 'text')},
            'pending_ranges': collapse_ranges(plan['local']),
            'risk_ranges': collapse_ranges(plan['image']),
            'image_ranges': collapse_ranges(plan['R3']),
            'reused_ranges': collapse_ranges(plan['reused']),
            'tip': '范围为从1开始的闭区间。未返回正文，不计为已读。local 等待本地核验，image 为候选，image_ranges 为未解R3，勿批量核图。',
        }

    out: dict = {
        'target': target, 'total_pages': total, 'returned': len(items),
        'next_page': next_page, 'risk_pages': risk_pages, 'badge_pages': badge_pages, 'pages': items,
    }
    if single_file and tpath.is_dir():
        out['files'] = [catalog.rel(targets[0])]
    if pending:
        out.update(
            pending_local=pending,
            complete=False,
            warning='待本地核验页仅供预览。待后台处理后重读，急用时逐页查原图，不得忽略未核页。',
        )
    out['image_pages'] = [
        e.get('idx', e['page']) for e in items
        if e.get('level') == 'R3' and e.get('visual_check', {}).get('state') != 'resolved'
    ]
    context_pages = [e.get('idx', e['page']) for e in items if e.get('formula_level') == 'R2'
                     and e.get('level') != 'R3' and not e.get('visual_check')]
    if context_pages:
        out['formula_context_pages'] = context_pages
        out['formula_hint'] = 'summary_check 的 formula_context 按页序字符串传同页消歧原文至少6字，仍不明核图并 save_visual_check'
    if risk_pages:
        out['tip'] = visual_cache.RULE
    return out
