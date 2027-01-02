"""Millisecond intervals, subtitle text and bounded batch-local PCM reuse."""
from __future__ import annotations

import html
import re


SIDE = {'.srt', '.vtt', '.ass', '.ssa'}


_RE_SUB_TAG = re.compile(r'</?(?:b|i|u|font|s)(?:\s[^>]*)?>|{\\[^}]*}', re.I)
_RE_WS = re.compile(r'\s+')


def ms(t: str) -> int:
    h, m, s, f = map(int, re.split(r'[:,.]', t))
    return ((h * 60 + m) * 60 + s) * 1000 + f


def clock(n: int) -> str:
    s = n // 1000
    return f'{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}'


def clean(s: str) -> str:
    return _RE_WS.sub(' ', html.unescape(_RE_SUB_TAG.sub('', s))).strip()


def windows(start: int, end: int, span=24000):
    if span <= 900:
        raise ValueError('Window must exceed the 900 ms overlap')
    while start < end:
        stop = min(end, start + span)
        if end - stop < (950 if span == 24000 else 1700):
            stop = end
        yield start, stop
        if stop >= end:
            break
        start = stop - 900


def gaps(rows, duration: int, span=24000):
    cursor = 0
    for a, b, _ in rows:
        if a - cursor >= 350:
            yield from windows(cursor, a, span)
        cursor = max(cursor, b)
    if duration - cursor >= 350 or not rows:
        yield from windows(cursor, duration, span)


def resume_windows(rows, duration, done):
    # Keep the original grid for partially completed legacy jobs. Completed jobs
    # return earlier and never require a new cache key or duplicate entries.
    todo = list(gaps(rows, duration))
    if done and not done.issubset(todo):
        legacy = list(gaps(rows, duration, 22000))
        if not done.issubset(legacy):
            raise ValueError('已有片段与分段范围不一致，已保留原记录')
        return legacy
    return todo


class AudioWindow:
    """Per-batch PCM reuse for alignment, bounded even on multi-hour courses."""
    def __init__(self, limit=24 * 1024**2):
        from collections import OrderedDict
        self.chunks = OrderedDict()
        self.limit = limit
        self.size = 0

    def remember(self, key, buf):
        if len(buf) > self.limit or not buf:
            return
        self.take(key)
        while self.size + len(buf) > self.limit:
            self.size -= len(self.chunks.popitem(last=False)[1])
        self.chunks[key] = buf
        self.size += len(buf)

    def take(self, key):
        buf = self.chunks.pop(key, None)
        if buf is not None:
            self.size -= len(buf)
        return buf
