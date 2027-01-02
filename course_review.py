"""Pure card lifecycle rules. No database writes or model calls."""
import re
from typing import NamedTuple


_RE_CONTINUATION = re.compile(
    r'上(?:一)?(?:页|式|图|表|例|节|段)|前(?:一)?(?:页|式|图|表|例|节|段)|上述条件|续前页|接上文|'
    r'\b(?:previous|preceding)\s+(?:page|equation|figure|table|example|section)\b',
    re.I,
)


def check_receipts(r, stage):
    if stage not in ('analysis', 'review'):
        raise ValueError('需写明阶段和笔记')
    if r['alias'] or not r['uid']:
        raise ValueError('请先预处理并在原始单元上保存')
    is_review = stage == 'review'
    if is_review and not r['card']:
        raise ValueError('缺初稿')
    if r['seen'] != (2 if is_review else 1):
        raise ValueError('请先按对应阶段 full_read')
    if r['route'] == 'image' and r['picture'] != (2 if is_review else 1):
        raise ValueError('请先调用 page_image 核对该轮完整原图')
    return is_review


class Decision(NamedTuple):
    review: int
    checked: int
    request_image: bool = False


def decide(row, *, strict, is_review, doubts, formulas, portable):
    """Return the persisted flags and whether to check for an available original."""
    uncertain = bool(doubts.strip())
    why = row['why'] or ''
    if is_review or strict:
        needs = bool(row['review'] or uncertain or formulas or portable)
        return Decision(int(needs), int(is_review))
    if row['picture'] == 1:
        needs = uncertain or portable or '抽检' in why or '主动回查' in why
        return Decision(int(needs), int(not needs))
    unknown = bool(formulas) and '公式等级' not in why
    needs = bool(row['review'] or uncertain or unknown or portable)
    return Decision(int(needs), 0, row['route'] == 'text' and (uncertain or unknown))
