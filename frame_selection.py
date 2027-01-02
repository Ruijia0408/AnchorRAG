"""Select stable frames and small symbol changes on the 250 ms sample grid."""
from __future__ import annotations


def metric(x, y) -> tuple[float, float, int]:
    import cv2
    import numpy as np

    delta = cv2.absdiff(x, y)
    changed = cv2.inRange(delta, (0, 0, 0), (32, 32, 32))
    cells = 1 - cv2.resize(changed, (32, 18), interpolation=cv2.INTER_AREA).astype('float32') / 255
    return float(cells.mean()), float(cells.max()), int(np.count_nonzero(cells > 0.07))


def symbol(x, y) -> bool:
    import cv2
    import numpy as np

    mask = (np.max(cv2.absdiff(x, y), axis=2) > 60).astype(np.uint8)
    n, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    if not 1 < n <= 10:
        return False
    for _, _, w, h, area in stats[1:]:
        if 7 <= area <= 300 and max(w, h) >= 4 and min(w, h) <= 5 and area >= w * h * 0.4:
            return True
    return False


def select(arr, start: int, end: int, ref=None, last: int = -10000):
    """Pick stable changes relative to last selected image, with motion checkpoints."""
    prev = None
    for i, im in enumerate(arr):
        t = start + i * 250
        if t >= end:
            break
        after = metric(im, arr[i + 1]) if i + 1 < len(arr) else (1, 1, 100)
        stable = after[0] < 0.003 and after[2] <= 3
        if ref is None:
            if not stable and i < min(3, len(arr) - 1):
                prev = after
                continue
            reason = '开场'
        else:
            m = metric(ref, im)
            different = m[0] >= 0.003 or m[2] >= 3 or m[1] >= 0.18
            if stable and t - last >= 500 and 0.000045 < m[0] < 0.0015 and symbol(ref, im):
                reason = '小符号变化'
            elif not different:
                if t - last < 30000 or m[0] < 0.0004:
                    prev = after
                    continue
                reason = '微小变化抽检'
            elif stable and t - last >= 500:
                reason = '页面切换' if m[0] > 0.06 else '局部变化'
            elif t - last >= 5000 and (i + 1 < len(arr) or t + 250 >= end):
                reason = '连续动态抽检'
            elif prev and prev[0] > 0.12 and after[0] > 0.12 and m[0] > 0.12 and t - last >= 1750:
                reason = '快速切换'
            else:
                prev = after
                continue
        yield t, reason, im
        ref, last, prev = im, t, after
