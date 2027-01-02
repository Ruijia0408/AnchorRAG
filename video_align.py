"""Evidence-preserving local multimodal candidate links. No generated claims."""
from __future__ import annotations

import bisect
import collections
import functools
import hashlib
import json
import math
import re
import unicodedata
from pathlib import Path

from dbcore import table_exists
import media_store
from video_evidence import separate_hints, short_time

REV = 'bge-m3+anchors-2'

_STOPWORDS = set(
    '这个 那个 我们 这里 大家 然后 就是 这边 可以 看到 一个 现在 接下 下来 公式 这样 时候 如果 需要 点击 页面 进行 所以 可以 的是'.split()
)
_RE_ANCHOR_TOK = re.compile(r'[a-z][a-z0-9_+.-]{1,}|(?<!\w)[+-]?\d+(?:\.\d+)?%?')
_RE_CJK_PHRASE = re.compile(r'[\u3400-\u9fff]{2,}')
_RE_NUM = re.compile(r'(?<![0-9.])[+\-]?\d+(?:\.\d+)?%?')
_RE_FORMULA = re.compile(r'[=≈≤≥∫∑√±≠]|[a-z]\s*[-+*/^]\s*\w')
_RE_MATHREF = re.compile(r'公式|代入|等于|推导|平方|方程|求导|分母|除以|加上|减去|两边')
_RE_GESTURE = re.compile(r'这个|这一|上面|此处|图中|这里|下方')
_RE_LONE_DEICTIC = re.compile(r'(?:这个|这里|那里|那个|上面|下方|这个地方)[。！？! ]*')


def schema(c) -> None:
    c.execute('create table if not exists av_match(sig text primary key, result text not null)')


def norm(s: str) -> str:
    return unicodedata.normalize('NFKC', s).casefold().replace('−', '-').replace('百分之', '')


def anchors(s: str) -> set[str]:
    words = set(_RE_ANCHOR_TOK.findall(s))
    for phrase in _RE_CJK_PHRASE.findall(s):
        words.update(phrase[i:i + 2] for i in range(len(phrase) - 1))
    return words.difference(_STOPWORDS)


def numbers(s: str) -> set[str]:
    return set(_RE_NUM.findall(s))


def formula(s: str) -> bool:
    return bool(_RE_FORMULA.search(s))


def match(a: int, b: int, text: str, candidates, vec) -> list:
    query = norm(text)
    if not candidates or _RE_LONE_DEICTIC.fullmatch(query):
        return []
    qa = anchors(query)
    qn = numbers(query)
    mathref = bool(_RE_MATHREF.search(query)) or formula(query)
    gesture = mathref or bool(_RE_GESTURE.search(query))

    texts = [norm(f[1]) for f in candidates]
    tokens = [anchors(t) for t in texts]
    df = collections.Counter(x for s in tokens for x in s)
    formula_text_count = len({x for x in texts if formula(x)})
    ranked = []
    qv = None

    for (t, body, flag), s, ta in zip(candidates, texts, tokens):
        common = qa & ta
        fn = numbers(s)
        shared = fn & qn
        equation = mathref and formula(s)
        if qn and fn and not shared:
            continue
        if qn and fn and (qn - fn) and (fn - qn) and len(qn) < 3 and len(fn) < 3:
            continue
        if equation and len(query) < 36 and any(op in query for op in ('不等于', '≠')) and '=' in s and '≠' not in s:
            continue
        if not common and not equation and not shared and len(query) < 8:
            continue
        if qv is None:
            qv = vec(query)
        similarity = float(qv @ vec(s))
        weight = sum(1 + math.log((len(texts) + 1) / (1 + df[x])) for x in common)
        rare = bool(weight >= 2.4 or any(len(x) >= 4 for x in common))
        if not (rare or shared or equation or similarity >= 0.72):
            continue
        if not rare and not shared and not equation and not qa:
            continue
        if not common and not shared and equation and formula_text_count > 1:
            continue
        distance = max(a - t, t - b, 0)
        score = (
            0.55 * similarity
            + 0.20 * min(1, weight / 6)
            + 0.12 * bool(shared)
            + 0.12 * equation
            + 0.09 * math.exp(-distance / 3000)
            - 0.06 * bool(flag)
        )
        if score < 0.43 and not (equation and (shared or gesture) and distance <= 1000):
            continue
        cue = '公式' if equation else '数值' if shared else '术语' if rare else '语义'
        ranked.append((score, t, cue, flag, s))

    ranked.sort(reverse=True)
    if not ranked:
        return []
    best = ranked[0]
    if best[2] == '公式' and len(ranked) > 1 and best[0] - ranked[1][0] < 0.035 and best[4] != ranked[1][4] and not qn:
        return []
    if best[2] == '语义' and len(ranked) > 1 and best[0] - ranked[1][0] < 0.045:
        return []
    return [best[1], best[2] + ('·存疑' if best[3] else '')]


_SPOKEN = re.compile(
    r'(?<![零〇一二两三四五六七八九十百千万亿点负第几多到\d.])'
    r'(负?)([一二三四五六七八九]?十[一二三四五六七八九]?|[零一二两三四五六七八九])'
    r'(?:点([零一二三四五六七八九]{1,6}))?'
    r'(?=\s*(?:毫安|微安|安培|毫伏|伏特|欧姆|千欧|毫米|厘米|纳米|毫秒|秒|千赫兹|兆赫兹|赫兹|摄氏度))')
_DIGITS = str.maketrans('零一二三四五六七八九两', '01234567892')


def spoken_quantities(text):
    """Conservative 0–99 spoken measurements, for matching only."""
    from anchor_qa import quantities
    def convert(match):
        sign, whole, fraction = match.groups()
        whole = whole.translate(_DIGITS)
        if '十' in whole:
            left, right = whole.split('十')
            whole = (left or '1') + (right or '0')
        decimal = '.' + fraction.translate(_DIGITS) if fraction else ''
        return ('-' if sign else '') + whole + decimal
    return quantities(_SPOKEN.sub(convert, text))


def earlier_slide(text, frame, start):
    """A distant match is a reference to an earlier frame, not proof it stayed visible."""
    t, body, flag = frame
    if flag or not 45000 <= start - t <= 180000:
        return False
    query, slide = norm(text), norm(body)
    values = numbers(query)
    if not values or not values.issubset(numbers(slide)):
        return False
    from anchor_qa import quantities
    measured = quantities(text)
    if not measured or not measured.issubset(quantities(body)):
        return False
    terms = [s for s in anchors(query) & anchors(slide) if not numbers(s)]
    return len(terms) >= 3


def groups(events):
    frames = [(r[0], r[4], r[5]) for r in events if r[2] == 'frame' and r[4] and '无正文' not in r[4] and '输出超长' not in r[4]]
    times = [f[0] for f in frames]
    all_times = [r[0] for r in events if r[2] == 'frame']
    for a, b, src, _, text, flag, _ in events:
        if src == 'frame' or not text or flag or not frames:
            continue
        l = bisect.bisect_left(times, a - 4500)
        r = bisect.bisect_right(times, b + 4500)
        if l > 0 and (l == r or times[l] > a) and a - times[l - 1] < 45000:
            l -= 1
        cand = frames[l:r]
        if not cand and l and earlier_slide(text, frames[l-1], a):
            # Even an unreadable or blank intervening slide breaks continuity.
            previous = bisect.bisect_right(all_times, a) - 1
            if previous >= 0 and all_times[previous] == times[l-1]:
                cand = [frames[l-1]]
        if not cand:
            continue
        # Filter before signing, so cached links cannot bypass these checks.
        if _RE_NUM.search(text):
            from anchor_qa import quantities
            spoken = quantities(text)
            if spoken:
                cand = [(t, body, flag) for t, body, flag in cand
                        if not (flag and a-t > 4500)
                        and (not (shown := quantities(body)) or not spoken.isdisjoint(shown))]
        if not cand:
            continue
        sig = hashlib.sha256(json.dumps([REV, a, b, text, cand], ensure_ascii=False).encode('utf-8')).hexdigest()
        yield (a, b, src), sig, text, cand


def _link(start, result):
    t, label = result
    if start - t >= 45000:
        label += '·较早画面待核'
    return [start, t, label]


def resolve(c, events, vec=None, guard=None, voice=None) -> dict:
    import audio_local

    index: dict = {}
    if not table_exists(c, 'av_match'):
        return index
    times = audio_local.saved(c, voice)
    owners = {}
    following = {}
    contradicted = set()
    frame_times = [r[0] for r in events if r[2]=='frame']
    expanded = []
    for r in events:
        a, b, src, _, text, flag, _ = r
        phrases = audio_local.phrases(text, a, b, times.get((a, b))) if src == 'asr' else [(a, b, text)]
        if len(phrases) < 2:
            expanded.append(r)
            continue
        for i, (x, y, body) in enumerate(phrases):
            code = f'phrase:{a}:{i}'
            owners[x, y, code] = (a, b, src)
            if i+1 < len(phrases) and body.rstrip().endswith(('，', ',')):
                start, end, tail = phrases[i+1]
                if start-y <= 700 and spoken_quantities(tail) and not spoken_quantities(body):
                    following[x, y, code] = (end, tail)
            expanded.append((x, y, code, body, body, flag, ''))

    for key, sig, text, cand in groups(expanded):
        row = c.execute('select result from av_match where sig=?', (sig,)).fetchone()
        if row:
            result = json.loads(row[0])
        elif vec is None:
            continue
        else:
            if guard:
                guard()
            result = match(key[0], key[1], text, cand, vec)
            c.execute('insert or ignore into av_match values(?,?)', (sig, json.dumps(result, ensure_ascii=False)))
            c.commit()
        if result:
            owner = owners.get(key, key)
            # Check after both inference and cache lookup. A title-only match
            # must not mask a contradictory measurement after a short comma.
            t = result[0]
            measurement = text if _SPOKEN.search(text) else ''
            if key in following:
                end, tail = following[key]
                j = bisect.bisect_right(frame_times, t)
                if t <= key[0] and (j == len(frame_times) or frame_times[j] >= end):
                    measurement = tail
            if measurement:
                from anchor_qa import quantities
                body = next((s for stamp,s,_ in cand if stamp==t), '')
                shown = quantities(separate_hints({},t,body))
                spoken = spoken_quantities(measurement)
                if shown and spoken:
                    if shown.isdisjoint(spoken):
                        contradicted.add(owner)
                        continue
                    if spoken <= shown:
                        result = [t, result[1]+'·量值相符']
            choices = index.setdefault(owner, [])
            if not any(v[1] == result[0] for v in choices):
                choices.append(_link(key[0], result))

    if owners and vec is None:
        needed = set(owners.values()) - index.keys() - contradicted
        for key, sig, _, _ in groups(events):
            if key not in needed:
                continue
            row = c.execute('select result from av_match where sig=?', (sig,)).fetchone()
            if row and (old := json.loads(row[0])):
                index[key] = [_link(key[0], old)]
    return index


def records(c, job: str, voice: str):

    return c.execute("""
        select a,b,src,raw,clean,flag,attempts from speech_part where job=? union all
        select e.t,e.t,'frame',f.body,f.body,f.flag,e.reason from video_event e
        join video_pick k using(job,t) join video_fact f on f.frame=e.frame and f.version=?
        where e.job=? order by 1,2,3
    """, (voice, media_store.VERSION, job)).fetchall()


def build(c, gate=None) -> None:
    import retrieval_runtime

    schema(c)
    items = c.execute("""
        select l.path,l.h,l.job from speech_link l join media_info i on l.path=i.path and l.h=i.h
        join media_slot m on l.path=m.path where m.kind='视频' and m.state in ('done','risk')
    """).fetchall()

    @functools.lru_cache(384)
    def vector(text: str):
        return retrieval_runtime.vector(text[:1200])

    old_phase = getattr(gate, 'phase', None)
    try:
        if gate and hasattr(gate, '__dict__'):
            gate.phase = '关联视频画面与语音'
        total = len(items)
        for i, (p, h, voice) in enumerate(items, 1):
            job = media_store.key(h)
            if media_store.status(c, h)['state'] not in ('done', 'risk'):
                continue

            def check():
                if gate:
                    gate(Path(p), i, total, 1)

            check()
            resolve(c, records(c, job, voice), vector, check, voice)
    finally:
        vector.cache_clear()
        if gate and hasattr(gate, '__dict__'):
            if old_phase is None:
                gate.__dict__.pop('phase', None)
            else:
                gate.phase = old_phase


def attach(out: dict, links: dict, rows) -> dict:
    label = short_time

    selected = [(a, (t, why)) for r in rows for a, t, why in links.get(tuple(r[:3]), [])]
    if selected:
        out['av_candidates'] = '；'.join(f'{label(a)}→{label(t)}({why})' for a, (t, why) in selected)
    return out
