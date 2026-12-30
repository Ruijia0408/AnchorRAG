"""Light reading only. Never change evidence, audit status or full-job policy."""
from __future__ import annotations

import json
import re

TIP = '顺读全部正文、角标和异色。risk_pages仅候选，image_pages为R3优先核图，R2先对照上下文，仅核心疑点未解时看图，R1通常跳过。每页最多一次，未解标页码。复查提示非原文。'
SUP = '⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻'
_SUP_TABLE = str.maketrans(SUP, '0123456789+-')

_RE_DIGIT_SPACE = re.compile(r'(?<=\d)\s+(?=\d)')
_RE_TRAIL_EQ = re.compile(r'(?<=\S)\s+[(（]\d+[.．]\d+[)）]\s*$')
_RE_NON_DIGIT_SPACE = re.compile(r'(?<!\d)\s+|\s+(?!\d)')
_RE_SUP_RUN = re.compile(f'[{SUP}]+')
_RE_CARET_SINGLE = re.compile(r'\^([+-]|\d)(?![0-9])')
_RE_MAG = re.compile(r'10\^\{([+-]?\d+)\}')
_RE_UNIT = re.compile(r'([+\-−]?\d+(?:\.\d+)?)([μµnumcdkM]?(?:m|L|mol|g|s|Pa|J|V|A|Hz|W|K))(?:\^\{([+-]?\d+)\})?')
_RE_SEC_NUM = re.compile(r'\d+(?:\.\d+)+[\u3400-\u9fff]+')
_RE_LEAD_NUM = re.compile(r'^[\d.]+')
_RE_EMPTY_TAG = re.compile(r'\[(无正文|视觉主体|纯图)\]')
_RE_PK_NEG = re.compile(r'pK[_\s{]*[aAbBₐ]?[} ]*\s*[=≈]\s*[-−]\s*\d')
_RE_TEN_NEG = re.compile(r'10\s*(?:\^?\{?\s*[-−]|⁻)')
_RE_ORDER = re.compile(r'级反应|反应级数')
_RE_MOL = re.compile(r'mol|摩尔')
_RE_PURE_IMG_HINT = re.compile(r'示意图|结构图|关系图|连线|流程图|不清|无法辨认')
_RE_GRAPH_A = re.compile(r'曲线|横坐标|纵坐标|坐标轴|流程图|结构示意图|电路图|拓扑图|配位原子|配位体示例')
_RE_GRAPH_B = re.compile(r'图\s*\d|示意图|结构图|配位原子|流程图|电路图|拓扑图|坐标轴')
_RE_FIG_REL = re.compile(r'图\s*\d+[.-]\d+.{0,22}(温度|速率|关系|变化)')
_RE_GARBLE = re.compile(r'不清|无法辨认|\ufffd')
_RE_MATH_HINT = re.compile(r'[=≈±∫√]|公式|图表')
_RE_EXERCISE = re.compile(r'第\s*\d+\s*题|习题')
_RE_SIGN_ERR = re.compile(r'分母写在|写在了分子|分子分母|指数.{0,6}错|正负号|符号相反|漏负号|箭头方向错误|括号层级错误|可逆符号|缺少上标')
_RE_DATA_LOC = re.compile(r'表.*数据|数值|系数|单位|分母|指数|公式|常数|反应式')
_RE_NUM_EXACT = re.compile(r'[+\-−]?\d+(?:\.\d+)?')
_RE_RATE_PK = re.compile(r'速率常数|pK[_\\{ ]*[aA]|pKₐ')
_RE_RATE_EV = re.compile(r'单位|符号|负号|pK|速率常数')
_RE_EXERCISE_QR = re.compile(r'习题|二维码')
_RE_FIG_REF = re.compile(r'如图|见图|图表|图\s*\d')


def issues(conn, uid: str) -> list[tuple[str, str, str]]:
    row = conn.execute(
        "select s.body from second_pass s join outline o using(uid) where s.uid=? and s.version=o.updated and s.state='risk'",
        (uid,),
    ).fetchone()
    if not row or not str(row[0]).startswith('__AUDIT_JSON__'):
        return []
    try:
        data = json.loads(row[0][14:])
    except ValueError:
        return []
    if not isinstance(data, list):
        return []
    return [
        tuple(str(x.get(k) or '').strip() for k in ('where', 'expected', 'got'))
        for x in data
        if isinstance(x, dict)
    ]


def norm(x: str) -> str:
    # Preserve digit boundaries, case, signs, powers, and trailing significant zeros.
    x = _RE_DIGIT_SPACE.sub(' ', x.strip())
    return _RE_NON_DIGIT_SPACE.sub('', _RE_TRAIL_EQ.sub('', x))


def power(x: str) -> str:
    x = _RE_SUP_RUN.sub(lambda m: '^{' + m[0].translate(_SUP_TABLE) + '}', x)
    return _RE_CARET_SINGLE.sub(r'^{\1}', x)


def same(a: str, b: str) -> bool:
    return bool(a and b and power(norm(a)) == power(norm(b)))


def conflict(a: str, b: str) -> str:
    if not a or not b:
        return ''
    x, y = power(norm(a)), power(norm(b))
    mx, my = _RE_MAG.findall(x), _RE_MAG.findall(y)
    if mx and my and mx != my:
        return '数量级'
    u, v = _RE_UNIT.fullmatch(x), _RE_UNIT.fullmatch(y)
    if u and v and u.groups()[1:] != v.groups()[1:]:
        return '单位'
    if _RE_SEC_NUM.fullmatch(x) and _RE_LEAD_NUM.sub('', x) == _RE_LEAD_NUM.sub('', y):
        return '编号'
    return ''


def grade(conn, uid: str, text: str, flags: list[str], dec: dict) -> tuple[str, str]:
    if dec['action'] == 'local':
        return 'pending', ''
    if dec['action'] != 'image':
        return dec.get('formula_level', 'R0'), dec.get('reason', '')
    why = dec['reason']
    if dec.get('formula_level') == 'R3':
        return 'R3', why
    stripped = text.strip()
    if dec['basis'] in ('核验失败', '提取失败') or not stripped or _RE_EMPTY_TAG.search(text):
        return 'R3', '缺少可靠正文'
    if _RE_PK_NEG.search(text) and _RE_TEN_NEG.search(text):
        return 'R3', '核负对数与常数指数的符号'
    if '速率常数' in text and '单位' in text and _RE_ORDER.search(text) and _RE_MOL.search(text):
        return 'R3', '核反应级数与速率常数量纲'
    if 'pure_image' in flags and (len(stripped) < 55 or _RE_PURE_IMG_HINT.search(text)):
        return 'R3', '图像关系或文字未明'
    if _RE_GRAPH_A.search(text) and _RE_GRAPH_B.search(text):
        return 'R3', '核图形趋势或连接关系'
    if _RE_FIG_REL.search(text):
        return 'R3', '核图中变量关系'
    if _RE_GARBLE.search(text) and _RE_MATH_HINT.search(text):
        return 'R3', '公式或图表有不可辨字符'

    rows = issues(conn, uid) if dec['basis'] == '发现疑点' else []
    diffs = []
    conditional = ''
    for loc, a, b in rows:
        if same(a, b):
            continue
        kind = conflict(a, b)
        if kind in ('数量级', '单位'):
            hint = f'{loc[:12]}·{kind}冲突，转录:{b[:22]}，复查候选:{a[:22]}'
            if _RE_EXERCISE.search(loc):
                conditional = f'{hint}，引用该题前核图'
                continue
            return 'R3', hint
        evidence = f'{loc} {a} {b}'
        if _RE_SIGN_ERR.search(evidence):
            return 'R3', f'{loc[:20]}·核符号或位置'
        if _RE_DATA_LOC.search(loc) and _RE_NUM_EXACT.fullmatch(a) and a != b:
            return 'R3', f'{loc[:16]}·转录:{b[:12]}，复查候选:{a[:12]}'
        if _RE_RATE_PK.search(text) and _RE_RATE_EV.search(evidence):
            return 'R3', '核常数符号或量纲'
        if loc:
            diffs.append(loc)

    if conditional:
        return 'R2', conditional
    if rows and all(conflict(a, b) == '编号' or same(a, b) for _, a, b in rows) and diffs:
        return 'R2', '小节编号不一致·按目录确认'
    if diffs:
        return 'R2', diffs[0][:22] + ('·数值差异' if 'PDF' in diffs[0] else '·疑有差异')
    if rows and all(same(a, b) for _, a, b in rows):
        return 'R1', '仅排版或等价上标差异'
    if why == '抽检':
        return 'R1', '抽检'
    if '复杂图形' in why and _RE_EXERCISE_QR.search(text) and not _RE_FIG_REF.search(text):
        return 'R1', '习题区图形'
    if '复杂图形' in why or 'pure_image' in flags or (set(flags) & {'figure_heavy', 'vector_heavy'}):
        return 'R3', '图形关系待核'
    return 'R2', why[:30] or '内容待核'
