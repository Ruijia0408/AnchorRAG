"""Formatting and provenance for merged speech and frame evidence."""
from __future__ import annotations

from collections import Counter
import json
import re

from media_timeline import clock


_RE_PACK_REF = re.compile(r'〔\d+〕')
_RE_PACK_SKIP = re.compile(r'\d+:\d\d:\d\d|\d+(?:\.\d+)?s 画面|前\d+行同')


def label(t: int) -> str:
    return clock(t) + (f'.{t % 1000:03d}' if t % 1000 else '')


def short_time(t: int) -> str:
    return f'{t // 1000}' + (f'.{t % 1000:03d}').rstrip('0').rstrip('.') + 's'


_VISUAL_HINT = re.compile(r'\[视觉主体[：:]\s*([^\]\n]+)\]')
_HINT_WARNING = '机器推测的视觉主体，不能当作原文，请按时间回查视频帧'


def separate_hints(out, t, text):
    """Keep model descriptions out of compact transcripts without editing cached evidence."""
    def collect(match):
        out.setdefault('visual_hints', []).append(
            dict(time_ms=t, description=match[1].strip(), warning=_HINT_WARNING))
        return ''
    if not text or '[视觉主体' not in text:
        return text
    return _VISUAL_HINT.sub(collect, text).strip()


def annotate_raw(out):
    for segment in out['segments']:
        if segment['source']=='frame' and _VISUAL_HINT.search(segment['text'] or ''):
            separate_hints(out,segment['start_ms'],segment['text'])
            segment['visual_warning']=_HINT_WARNING


def render_rows(rows, out: dict, *, connection=None, job=None, compact) -> dict:
    blocks = []
    audio = []
    known: dict[str, int] = {}
    last = None

    def flush():
        if audio:
            txt = compact(audio,connection=connection,job=job)
            if txt:
                blocks.append(txt)
            audio.clear()

    for a, b, src, orig, txt, flag, x in rows:
        if src != 'frame':
            audio.append((a, b, src, orig, txt, flag, x))
            continue
        txt = separate_hints(out,a,txt)
        if not txt or (txt.strip() == '[无正文]' and not flag) or (txt == last and not flag):
            continue
        flush()
        lines = txt.splitlines()
        prior = known.get(txt)
        if prior is not None and not flag:
            part = f'同 {short_time(prior)} 画面'
        else:
            part = txt
            if last and not flag:
                old = last.splitlines()
                n = 0
                while n < min(len(old), len(lines)) and old[n] == lines[n]:
                    n += 1
                if n and n < len(lines) and sum(map(len, lines[:n])) > 22:
                    part = f'前{n}行同上一画面，其余如下\n' + '\n'.join(lines[n:])
            known[txt] = a
        blocks.append(f'{short_time(a)} 画面 {part}' + (f' ⚠{flag}' if flag else ''))
        last = txt
    flush()
    out['text'] = '\n'.join(blocks)
    return out


def pack(out: dict) -> dict:
    """Lossless substitution of repeated whole lines, local to one MCP response."""
    text = out.get('text', '')
    if len(text) < 900 or _RE_PACK_REF.search(text):
        return out
    lines = text.split('\n')
    if len(lines) > 12000:
        return out
    counts: Counter = Counter()
    for n in (1, 2, 3, 4, 6, 8):
        for i in range(len(lines) - n + 1):
            group = tuple(lines[i:i + n])
            if any(_RE_PACK_SKIP.match(line) or '⚠' in line for line in group):
                continue
            if sum(map(len, group)) >= 15:
                counts[group] += 1
    ranked = sorted(((sum(map(len, g)) * (k - 1) - 5 * k, g) for g, k in counts.items() if k > 1), reverse=True)
    refs: dict[str, str] = {}
    for score, group in ranked[:180]:
        if score < 32 or len(refs) >= 32:
            break
        n = len(group)
        pos = []
        i = 0
        while i + n <= len(lines):
            if lines[i] == group[0] and tuple(lines[i:i + n]) == group:
                pos.append(i)
                i += n
            else:
                i += 1
        value = '\n'.join(group)
        if (len(pos) - 1) * len(value) - 5 * len(pos) < 32:
            continue
        code = f'〔{len(refs) + 1}〕'
        refs[code] = value
        for idx in reversed(pos):
            lines[idx:idx + n] = [code]
    small = '\n'.join(lines)
    if refs and len(small) + len(json.dumps(refs, ensure_ascii=False)) + 45 < len(text) * 0.95:
        assert '\n'.join(refs.get(line, line) for line in lines) == text
        out = dict(out, text=small, repeat_lines=refs, reference_rule='文中独立的〔编号〕按 repeat_lines 原位展开，仅本批有效。')
    return out
