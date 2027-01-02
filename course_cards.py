"""Single-card transactions, partial batch retries and reopening reviews."""
from __future__ import annotations

import json
import sqlite3
import time

import adaptive_summary as adaptive
import course5
from course_review import check_receipts, decide
from course_store import get_unit, manifest
from pages3 import extract, mathpat, packed, visual
import policy
import structure
import summary_validation as validation


def full_save(
    job: str,
    unit: int,
    stage: str,
    note: str,
    points: list[str],
    chapter: str = '',
    formulas: list[str] | None = None,
    links: list[str] | None = None,
    doubts: str = '',
    portable: bool = False,
    reason: str = '',
    *, db, source_path,
) -> dict:
    if stage not in ('analysis', 'review') or not note.strip():
        raise ValueError('需写明阶段和笔记')
    points = list(dict.fromkeys(x.strip() for x in points if x.strip()))
    if not points and not reason.strip():
        raise ValueError('知识点为空必须写明原因')
    if any(policy.flat_fractions(f) for f in formulas or []):
        raise ValueError(policy.FORMULA_GUIDE)
    with db() as c:
        c.execute('begin immediate')
        m = manifest(c, job)
        strict = m['mode'] == 'strict' or bool(c.execute(
            "select 1 from summary_depth where j=? and n=? and tier='strict'", (job, unit)).fetchone())
        r = get_unit(c, job, unit)
        p = source_path(r)
        is_review = check_receipts(r, stage)
        if r['card']:
            c.execute('insert into history values(?,?,?,?)', (job, unit, time.time_ns(), r['card']))

        if r['route'] == 'media':
            x = course5.clip(c, r, {})
            source_text = ' '.join(t[4] for t in x['rows'])
        else:
            source_text = extract(p, r['page'])['text']
        if strict and is_review and r['route'] != 'media':
            verify = validation.fact_audit('\n'.join([note, *points]))
            if not extract(p, r['page']).get('bad'):
                verify.add(source_text, dict(unit=unit, file=r['name'], page=r['page']))
            issues = verify.result()['fact_conflicts']
            if issues and not doubts.strip():
                issue = issues[0]
                raise ValueError(f"复核发现事实差异：原文 {issue['expected']}，卡片 {issue['actual']}。修正或在 doubts 说明原图依据。")
        # Compare only with this unit's source, never a generated outline.
        formula_warning = ''
        if formulas and source_text and r['route'] != 'media':
            from anchor_qa import formula_disagreements
            changes = formula_disagreements(source_text, '\n'.join(formulas))
            symbols = [x['symbol'] for x in changes
                       if len(x['indexed']) == 1 and
                       {policy.equation_key(v) for v in x['indexed']} != {policy.equation_key(v) for v in x['observed']}]
            reviewed = (is_review and reason.strip() and not doubts.strip()
                        and '公式写法与本单元原文不同' in json.loads(r['card']).get('doubts', ''))
            if symbols and not reviewed:
                formula_warning = '公式写法与本单元原文不同，请核对条件和等价性：' + '、'.join(symbols)
                if formula_warning not in doubts:
                    doubts = '\n'.join(filter(None, [doubts, formula_warning]))
        source_text += ' ' + (structure.details(c, r['uid']) or {}).get('body', '')
        why_text = r['why'] or ''
        if '公式等级R3' in why_text and not visual(p) and not doubts.strip():
            raise ValueError('纯文本公式残缺，无对应原图。请在 doubts 标明原文疑点，勿猜测补写')
        if '公式等级R2' in why_text and r['route'] == 'text' and not is_review and not r['picture']:
            if not policy.context_supported(reason, source_text):
                if visual(p) or not doubts.strip():
                    raise ValueError('R2 请在 reason 引用同页消歧原文至少6字，或先 page_image；纯文字未解标 doubts')
        if (mathpat.search(source_text) or '数学' in r['why']) and not formulas and not reason.strip():
            raise ValueError('检测到公式或定理，请记录公式或填写无公式原因')

        card = {
            'note': note,
            'points': points,
            'chapter': chapter,
            'formulas': formulas or [],
            'links': links or [],
            'doubts': doubts,
            'portable': portable,
            'reason': reason,
        }
        imaged_in_analysis = not is_review and r['picture'] == 1
        needs, done_checked, request_image = decide(
            r, strict=strict, is_review=is_review, doubts=doubts, formulas=formulas, portable=portable)
        if request_image and visual(p):
            needs = 1
            c.execute("update unit set route='image' where j=? and n=?", (job, unit))

        c.execute(
            'update unit set card=?,checked=?,review=?,reuse=0,seen=0,picture=0 where j=? and n=?',
            (packed(card).decode('utf-8'), done_checked, needs, job, unit),
        )
        c.execute('delete from chapter where j=? and first<=? and last>=?', (job, unit, unit))
        return {
            'unit': unit,
            'next': 'review' if needs and not is_review else 'done',
            'visually_verified_in_analysis': bool(imaged_in_analysis and done_checked),
            'formula_warning': formula_warning,
        }


def save_batch(job: str, stage: str, cards: list[dict], *, db, full_save) -> dict:
    if any(isinstance(card, dict) and 'parts' in card for card in cards):
        with db() as c:
            for group in cards:
                if not isinstance(group, dict) or 'parts' not in group:
                    continue
                expanded = adaptive.expand([group])
                rows = [get_unit(c, job, part['unit']) for part in expanded]
                if any(r['name'] != rows[0]['name'] or r['route'] == 'media' for r in rows):
                    raise ValueError('跨页卡必须来自同一文档的连续页')
        cards = adaptive.expand(cards)
    if not 1 <= len(cards) <= 12:
        raise ValueError('一次1至12张卡')
    ok = []
    retry = []
    warnings = []
    seen = set()
    for entry in cards:
        unit = entry.get('unit') if isinstance(entry, dict) else None
        try:
            if type(unit) is not int or unit < 1:
                raise ValueError('unit 应为正整数')
            if unit in seen:
                raise ValueError('同一批次的单元不能重复，已保留前一张')
            data = dict(entry)
            n = data.pop('unit')
            if 'summary' in data:
                with db() as c:
                    allowed = c.execute("select 1 from summary_depth where j=? and n=? and tier='lite'",
                                        (job, n)).fetchone()
                short = data.get('summary')
                if not allowed or stage != 'analysis' or len(data) != 1 or not isinstance(short, str):
                    raise ValueError('仅自动模式普通页可用 unit、summary 简记')
                data = dict(note=short, points=[short])
            accept = data.pop('accept', False)
            if type(accept) is not bool:
                raise ValueError('accept 应为布尔值')
            if accept:
                if stage != 'review' or data:
                    raise ValueError('仅可接受无修改的复核卡')
                with db() as c:
                    original = get_unit(c, job, n)['card']
                    if not original:
                        raise ValueError('没有草稿')
                    data = json.loads(original)
            for name in ('points', 'formulas', 'links'):
                if name in data and (not isinstance(data[name], list) or not all(isinstance(t, str) for t in data[name])):
                    raise ValueError(f'{name} 应为字符串数组')
            for name in ('note', 'chapter', 'reason', 'doubts'):
                if name in data and not isinstance(data[name], str):
                    raise ValueError(f'{name} 应为字符串')
            if not isinstance(data.get('portable', False), bool):
                raise ValueError('portable 应为布尔值')
            saved = full_save(job, n, stage, **data)
            if saved and saved.get('formula_warning'):
                warnings.append(dict(unit=n, warning=saved['formula_warning']))
            ok.append(n)
            seen.add(n)
        except (ValueError, TypeError, KeyError) as exc:
            retry.append({'unit': unit, 'error': str(exc)})
        except sqlite3.OperationalError as exc:
            retry.append({'unit': unit, 'error': '数据库写入未确认，请核对任务进度后重试：' + str(exc)[:120]})
    return {'saved': ok, 'retry': retry, 'warnings': warnings}


def revisit(job: str, first: int, last: int, *, db, source_path, full_status) -> dict:
    with db() as c:
        get_unit(c, job, first)
        get_unit(c, job, last)
        if first > last:
            raise ValueError('范围')
        c.execute('delete from chapter where j=? and first<=? and last>=?', (job, last, first))
        for r in c.execute('select * from unit where j=? and n between ? and ?', (job, first, last)).fetchall():
            p = source_path(r)
            if not r['uid']:
                raise ValueError('请先预处理')
            new_route = 'media' if r['route'] == 'media' else ('image' if visual(p) else 'text')
            c.execute(
                "update unit set alias=null,review=1,checked=0,reuse=0,seen=0,picture=0,route=?,why='主动回查' where j=? and n=?",
                (new_route, job, r['n']),
            )
    return full_status(job)
