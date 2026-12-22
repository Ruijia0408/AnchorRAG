"""Batched lossless sampling. Fall back on individual seeks when timing is ambiguous."""
from __future__ import annotations

import hashlib
import struct
import subprocess

import media_v1
import source
import speech


def split_png(blob: bytes):
    i = 0
    size = len(blob)
    while i < size:
        start = i
        if blob[i:i + 8] != b'\x89PNG\r\n\x1a\n':
            raise ValueError('PNG')
        i += 8
        while True:
            if i + 12 > size:
                raise ValueError('PNG')
            n = struct.unpack_from('>I', blob, i)[0]
            tag = blob[i + 4:i + 8]
            i += 12 + n
            if i > size:
                raise ValueError('PNG')
            if tag == b'IEND':
                break
        yield blob[start:i]


def batch_png(p, idx: int, times: list[int], path_for, one) -> list[str]:
    if not times:
        return []
    if len(times) == 1:
        return [one(p, idx, times[0])]
    start = times[0]
    expr = '+'.join(
        f'gte(t,{(t - start) / 1000:.3f})*if(isnan(prev_pts),1,lt(prev_pts*TB,{(t - start) / 1000:.3f}))'
        for t in times
    )
    try:
        data = speech.run([
            '-ss', str(start / 1000), '-format_whitelist', media_v1.FORMATS,
            '-i', str(p), '-map', f'0:{idx}', '-an',
            '-vf', f"select='{expr}'", '-fps_mode', 'passthrough',
            '-frames:v', str(len(times)), '-vcodec', 'png', '-f', 'image2pipe', 'pipe:1',
        ])
        frames = list(split_png(data))
        if len(frames) != len(times):
            raise ValueError('time')
    except (ValueError, subprocess.SubprocessError):
        return [one(p, idx, t) for t in times]

    out = []
    for buf in frames:
        f = hashlib.sha256(buf).hexdigest()
        path = path_for(f)
        path.parent.mkdir(exist_ok=True, parents=True)
        if not path.exists() or source.digest(path) != f:
            source.atomic(path, buf)
        out.append(f)
    return out


def bar_only(prev, cur) -> bool:
    """Require a flat two-colour border, a moving tip and no other visible change."""
    import cv2
    import numpy as np

    diff = cv2.absdiff(prev, cur)
    mid = diff[3:-3]
    if np.any(mid > 48):
        return False
    if cv2.countNonZero(cv2.inRange(mid, (0, 0, 0), (32, 32, 32))) < mid.shape[0] * mid.shape[1] - 3:
        return False
    if np.count_nonzero(cv2.cvtColor(mid, cv2.COLOR_BGR2GRAY) > 24) > 6:
        return False
    for a, b in ((prev, cur), (prev[::-1], cur[::-1])):
        if np.any(cv2.absdiff(a[-3:], b[-3:]) > 36):
            continue
        x = np.flatnonzero(cv2.absdiff(a[0:1], b[0:1]).max(axis=(0, 2)) > 44)
        if not 2 <= len(x) <= 44 or np.ptp(x) > len(x) + 2:
            continue
        l, r = int(x[0]), int(x[-1])
        if l < 7 or r >= a.shape[1] - 8:
            continue
        edge = cv2.absdiff(a[:3], b[:3]).max(axis=2)
        if np.any(edge[:, :l - 1] > 44) or np.any(edge[:, r + 2:] > 44):
            continue
        for u, v in ((a, b), (b, a)):
            left = u[0, l - 7:l - 2].mean(axis=0)
            right = u[0, r + 3:r + 8].mean(axis=0)
            if np.max(np.abs(left - right)) < 58:
                continue
            if (
                np.max(np.abs(v[0, l:r + 1].mean(axis=0) - left)) < 42
                and np.max(np.abs(u[0, l:r + 1].mean(axis=0) - right)) < 42
                and np.mean(np.max(np.abs(v[0, :l] - left), axis=1) < 35) > 0.92
                and np.mean(np.max(np.abs(u[0, r + 1:] - right), axis=1) < 35) > 0.92
            ):
                return True
    return False
