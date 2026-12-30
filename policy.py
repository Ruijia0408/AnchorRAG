"""One evidence policy for lookup, sequential reading and balanced jobs."""
from __future__ import annotations

import re

from pages3 import mathpat, needs_vision, page_cues
import rounds
import structure as st

_RE_NOISE = re.compile(r'[\ufffd\ue000-\uf8ff]')
_RE_NOISE_NUM = re.compile(r'[\d=+\-][\ufffd\ue000-\uf8ff]|[\ufffd\ue000-\uf8ff][\d=+\-]')
_RE_DIAGRAM = re.compile(r'轨道图|结构图|流程图|坐标轴|示意图|如图|见图|电路图')


FORMULA_GUIDE = 'R0直接用，R1只还原排版，R2据原文消歧，仍不明或R3核原图。保留符号和条件，勿凭常识补式。'
_CONTEXT = '公式R2：用同页原文消歧，无法确定则核图'
_SIGNAL = re.compile(r'[=≈∝≡≠√∫∑]|\\(?:frac|sqrt|dfrac)|\b[A-Za-z]+[₂₃₄₊₋]|[A-Za-z0-9)]\s*/\s*\(|(?<![\d/])\d/[A-Za-z0-9]|[A-Za-z]/[A-Za-z]|[A-Za-z]\d{2,}[+−-]')
_BROKEN = re.compile(r'[\ufffd\ue000-\uf8ff□]|\[不清\]|[=^_/]\s*$|(?:符号|上下标|指数|正负号)(?:缺失|冲突|不清)')
_AMBIGUOUS = re.compile(
    r'/\s*(?:\d+[A-Za-zα-ω]|[A-Za-z]{2,}|[A-Za-z0-9]+\s*[+−-]\s*[A-Za-z0-9])'
    r'|√\s*[^(（{\s][^，。;\n]{0,16}[+−-]|[eE]\s*(?:\^?\s*[-−]\s*[A-Za-z]|[⁻-]\d)'
    r'|∫\s*[\d∞]|[A-Z][A-Za-z]*\d{2,}[+−-]|=\s*[A-Za-z]\s+[A-Za-z]\s*/'
    r'|[A-Za-z]\^[+-]?[A-Za-z0-9]{2,}|(?:矩阵|行列式)\s*[:：=]?\s*(?:\d+\s+){3}'
)


def formula_risk(text: str) -> str:
    """Highest structural risk on a page. Empty means no recognizable formula."""
    level = ''
    for line in re.split(r'[\n。；;]', text):
        line = line.strip().strip('$')
        if '://' in line and '=' not in line:
            continue
        if not _SIGNAL.search(line) and '矩阵' not in line and '行列式' not in line:
            continue
        stack = []
        pairs = {')': '(', ']': '[', '}': '{', '）': '（'}
        if _BROKEN.search(line):
            return 'R3'
        for ch in line:
            if ch in '([{（':
                stack.append(ch)
            elif ch in pairs and (not stack or stack.pop() != pairs[ch]):
                return 'R3'
        if stack:
            return 'R3'
        if _AMBIGUOUS.search(line):
            level = 'R2'
        elif flat_fractions(line) or ('/' in line and ('(' in line or _SCRIPT.search(line))):
            level = max(level, 'R1')
        else:
            level = max(level, 'R0')
    return level


def context_supported(quote: str, text: str) -> bool:
    # Verify provenance, not mathematical entailment. The agent checks meaning.
    quote = ''.join(quote.split())
    return len(quote) >= 6 and quote in ''.join(text.split()) and formula_risk(quote) not in ('R2', 'R3')


def equation_key(value: str) -> str:
    """Normalize explicit typesetting only. Keep signs, grouping and factor order."""
    value = re.sub(r'\\(?:mathrm|text)\s+([A-Za-z])', r'\1', value)
    x = re.sub(r'\\(?:left|right|,|;|!|quad)|\s+|\$', '', value.replace('−', '-'))
    x = re.sub(r'\\(?:mathrm|text)\{([A-Za-z]+)\}', r'\1', x)
    x = re.sub(r'([_^])\{([A-Za-z0-9+-])\}', r'\1\2', x)
    x = x.replace('²', '^2').replace('³', '^3').replace('₊', '_+').replace('₋', '_-')
    def group(v):
        return v if re.fullmatch(r'[a-zA-Z0-9]', v) else '(' + v + ')'
    for _ in range(4):
        x = re.sub(r'\\[dt]?frac\{([^{}]+)\}\{([^{}]+)\}', lambda m: group(m[1]) + '/' + group(m[2]), x)
    return x


def equations(text: str) -> set[str]:
    """Extract explicit assignments. Keep signs, case, powers and operand order."""
    out = set()
    if '=' not in text:
        return out
    for part in re.split(r'[\n，。；;：:、]|[\u3400-\u9fff]+|\${1,2}', text):
        if part.count('=') != 1:
            continue
        part = re.sub(r'\s+(?:[pP]\.?\s*\d+|[A-Z][a-z]{2,}-[A-Z][a-z]{2,}).*$', '', part.strip())
        part = re.sub(r'^(?:[-*#]+\s+|\d+\.\s+)', '', part)
        part = part.replace(r'\Delta', 'Δ').replace(r'\(', '').replace(r'\)', '')
        key = equation_key(part).strip(' .,，')
        lhs, sep, rhs = key.partition('=')
        if sep and rhs and len(rhs) <= 240 and re.fullmatch(r'[A-Za-zΑ-ω][A-Za-zΑ-ω0-9_{}]{0,32}', lhs):
            lhs = re.sub(r'_\{([a-zA-Z]+)\}$', r'_\1', lhs)
            out.add(lhs + '=' + rhs)
    return out


def _fingerprint(s):
    import hashlib
    return hashlib.sha256(s.encode()).hexdigest()[:32]


def _family(eq):
    return _fingerprint(re.sub(r'[+\-^_{}]', '', eq))


def equation_ids(text: str) -> dict[str, set[str]]:
    """Two fingerprints detect sign or script changes without storing excerpts."""
    ids = {}
    for eq in equations(text):
        ids.setdefault(_family(eq), set()).add(_fingerprint(eq))
    return ids


def changed_equations(expected, body: str) -> list[str]:
    return sorted(eq for eq in equations(body)
                  if _family(eq) in expected and _fingerprint(eq) not in expected[_family(eq)])


def transcription_risk(obj, visual, check):
    native = obj.get('text') or ''
    body = (visual or {}).get('body') or ''
    level = formula_risk(body or native)
    if check and check.get('state') == 'risk' and re.search('正负号|上下标|指数|公式|分母|符号', check.get('reason') or ''):
        return 'R3'
    if body and '=' in body and '=' in native and body != native:
        from anchor_qa import formula_disagreements
        for diff in formula_disagreements(native, body):
            if {equation_key(x) for x in diff['indexed']} != {equation_key(x) for x in diff['observed']}:
                return 'R3'
    return level


_SCRIPT = re.compile(r'[₀-₉₊₋⁰¹²³⁴-⁹⁺⁻]|[A-Za-z0-9][_^](?=[{A-Za-z0-9+-])')
_FRACTION = re.compile(r'\)\s*/\s*\(|[A-Za-z0-9₀-₉₊₋²³}]\s*/\s*\([^()\n]{1,90}[+−\-][^()\n]{1,90}\)')
_TEX_FRAC = re.compile(r'\\(?:d|t)?frac\s*\{')


def flat_fractions(text: str) -> list[dict]:
    """Flag likely linearized textbook fractions, not simple ratios, paths or units."""
    issues = []
    for n, line in enumerate(text.splitlines(), 1):
        if '/' not in line or not re.search(r'[=≈∝≡≠]|公式', line):
            continue
        for part in re.split(r'[。；;，]', line):
            if '://' in part or not _FRACTION.search(part):
                continue
            if _SCRIPT.search(part) or re.search(r'\([^()]{1,90}\)\s*/\s*\([^()]{1,90}\)', part):
                issues.append(dict(line=n, excerpt=part.strip()[:160]))
                break
        if len(issues) >= 10:
            break
    return issues


def check_typesetting(text: str) -> list[dict]:
    issues = flat_fractions(text)
    # Bare TeX in prose or a code fence won't render as maths in the final guide.
    prose = re.sub(r'(?s)\$\$.*?\$\$|\\\[.*?\\\]|\\\(.*?\\\)|\$[^$\n]+\$',
                   lambda m: '\n' * m[0].count('\n'), text)
    for n, line in enumerate(prose.splitlines(), 1):
        if _TEX_FRAC.search(line):
            issues.append(dict(line=n, excerpt=line.strip()[:160]))
            if len(issues) >= 10:
                break
    return issues


def needs_audit(uid: str, body: str, ev: dict, cue: dict) -> bool:
    flags = set(cue.get('flags', ()))
    if rounds.static_anomalies(body) or ev.get('draw') or (flags & {'figure_heavy', 'vector_heavy'}):
        return True
    if ev.get('bad') or 'pua_garble' in flags:
        raw = ev.get('native', '')
        if (
            not raw
            or '\ufffd' in raw
            or len(_RE_NOISE.findall(raw)) > max(2, len(raw) * 0.04)
            or _RE_NOISE_NUM.search(raw)
        ):
            return True
    return bool(mathpat.search(body) or rounds._COMPLEX_RE.search(body) or len(rounds.prose(body)) < 25)


def local_recheck(uid: str, visual: dict | None, check: dict | None, ev: dict, cue: dict) -> bool:
    if not visual or visual['state'] != 'candidate':
        return False
    if not check or check['state'] == 'deferred':
        return True
    if check['state'] != 'match':
        return False
    return check['model'] == 'large-pdf-skip' or (
        check['model'] in ('native-check', 'fast-pass') and needs_audit(uid, visual['body'], ev, cue)
    )


def ev_diagram(obj: dict, body: str) -> bool:
    return bool(obj.get('draw') or _RE_DIAGRAM.search(body))


def decide(conn, path, page_no: int, obj: dict, visual: dict | None, check: dict | None, cue: dict | None = None, strict: bool = False) -> dict:
    uid = obj['uid']
    level = transcription_risk(obj, visual, check)

    def _result(basis: str, action: str, why: str = '') -> dict:
        if action == 'text' and level == 'R2':
            why = _CONTEXT
        return {'basis': basis, 'action': action, 'reason': why, **({'formula_level': level} if level else {})}

    if not obj['visual']:
        return _result('原生文字', 'text')
    if strict:
        return _result('严格模式', 'image', '严格')
    if level == 'R3':
        return _result('公式冲突', 'image', '公式残缺、符号冲突或括号不配对')
    if visual and visual['state'] == 'verified':
        return _result('人工确认', 'text')
    if obj.get('error') or (visual and visual['state'] == 'failed'):
        return _result('提取失败', 'image', obj.get('error') or visual.get('reason') or '视觉提取失败')

    if visual and (visual.get('reason') or '').startswith('平铺转录'):
        reason = check.get('reason') if check and check['state'] == 'risk' else ''
        return _result('平铺转录', 'image', reason or visual['reason'])
    if visual and visual.get('reason', '').startswith('分区转录'):
        return _result('分区转录', 'image', visual['reason'])
    if cue is None:
        cue = page_cues(path, page_no)
    flags = set(cue.get('flags', ()))

    if not visual:
        if needs_vision(obj):
            return _result('待提取', 'local', '待本地提取')
        if (flags & {'vector_heavy', 'figure_heavy', 'pua_garble'}) or _RE_DIAGRAM.search(obj['text']) or (not level and mathpat.search(obj['text'])):
            return _result('原生文字', 'image', '公式或图形需核对')
        return _result('原生文字', 'text')

    if check and check['state'] in ('failed', 'risk'):
        return _result(
            '核验失败' if check['state'] == 'failed' else '发现疑点',
            'image',
            check['reason'] or '需核对原图',
        )
    if local_recheck(uid, visual, check, obj, cue):
        return _result('待本地核验', 'local', '尚无充分核验依据')
    if not check or check['state'] != 'match':
        return _result('未知', 'image', '缺少有效核验')

    basis = {'native-check': '文本层比对', 'fast-pass': '低风险规则'}.get(check['model'], '视觉核验')
    body = visual['body']
    if rounds.static_anomalies(body) or (len(body) > 3600 and basis == '视觉核验'):
        return _result(basis, 'image', '转录异常或超出核验长度')
    if basis == '视觉核验' and (flags & {'vector_heavy', 'figure_heavy'}) and (ev_diagram(obj, body) or len(rounds.prose(body)) < 55):
        return _result(basis, 'image', '复杂图形关系需看图')
    if int(uid[:8], 16) % 20 == 0:
        return _result(basis, 'image', '抽检')
    return _result(basis, 'text')


def lookup(conn, path, page_no: int) -> dict:
    import source

    row = conn.execute(
        'select uid from source_page where path=? and h=? and page=?',
        (str(path), source.key(path), page_no),
    ).fetchone()
    if not row:
        return {'basis': '未索引', 'action': 'local', 'reason': '待索引'}
    uid = row[0]
    return decide(conn, path, page_no, st.evidence(conn, uid), *rounds.preferred(conn, uid))
