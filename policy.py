"""One evidence policy for lookup, sequential reading and balanced jobs."""
from __future__ import annotations

import re

from pages3 import mathpat, needs_vision, page_cues
import rounds
import structure as st

_RE_NOISE = re.compile(r'[\ufffd\ue000-\uf8ff]')
_RE_NOISE_NUM = re.compile(r'[\d=+\-][\ufffd\ue000-\uf8ff]|[\ufffd\ue000-\uf8ff][\d=+\-]')
_RE_DIAGRAM = re.compile(r'轨道图|结构图|流程图|坐标轴|示意图|如图|见图|电路图')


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

    def _result(basis: str, action: str, why: str = '') -> dict:
        return {'basis': basis, 'action': action, 'reason': why}

    if not obj['visual']:
        return _result('原生文字', 'text')
    if strict:
        return _result('严格模式', 'image', '严格')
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
        if (flags & {'vector_heavy', 'figure_heavy', 'pua_garble'}) or mathpat.search(obj['text']):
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
