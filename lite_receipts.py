"""Lightweight reading has plan-scoped receipts, never deep-task seen or picture flags."""
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import adaptive_summary as adaptive
from course_store import load_plan
import page_reader
import policy
import summary_validation as validation


def record(c, plan_id, idx, entry):
    title = entry.get('topic', '')
    explicit = bool(adaptive.heading(entry['text']))
    c.execute('delete from summary_point where id=? and n=?', (plan_id, idx))
    c.executemany('insert or ignore into summary_point values(?,?,?)',
                  [(plan_id, idx, point) for point in entry.get('checklist', [])])
    c.execute('insert or replace into summary_topic values(?,?,?,?,?)',
              (plan_id, idx, entry.get('file', ''), title, explicit))
    # Keep the existing integer column backwards compatible with boolean receipts.
    risk = 0
    if entry.get('text_only_formula') and entry.get('formula_level') == 'R3':
        risk = 3  # No image exists; disclose the unresolved expression.
    elif entry.get('level') == 'R3':
        risk = 1
    elif entry.get('formula_level') == 'R2':
        risk = 2
    c.execute('delete from summary_equation where id=? and n=?', (plan_id, idx))
    if entry.get('formula_level') in ('R0', 'R1') and not entry.get('pending_local'):
        ids = policy.equation_ids(entry['text'])
        c.executemany('insert into summary_equation values(?,?,?,?)',
                      [(plan_id, idx, k, v) for k in ids for v in ids[k]])
    c.execute('insert or replace into summary_read values(?,?,?,?,?)',
              (plan_id, idx, bool(entry.get('pending_local')), risk,
               bool(entry.get('badges')) or 'star_icon' in entry.get('cues', [])))


@dataclass(frozen=True)
class Receipts:
    db: Callable
    docs: Path
    record = staticmethod(record)

    def bounds(self, plan_id, path, start, end, seq):
        plan = load_plan(self.db, plan_id)
        if plan['mode'] != 'lite' or (self.docs / plan['target']).resolve() != path:
            raise ValueError('计划与轻量读取目标不一致')
        if {str(p.relative_to(self.docs)): h for p, _, h, _ in seq} != dict(plan['snapshot']):
            raise ValueError('资料已变更，请重新规划')
        start, end = max(start, plan['start_page']), min(end, plan['end_page'])
        if start > end:
            raise ValueError('读取范围与计划无交集')
        return start, end


def audit_pages(plan_id, plan, context, body, cited, prose, *, db, bulk_cues):
    audit = validation.fact_audit(body if prose else '')

    def compare(index, entry):
        loc = dict(unit=index, file=entry.get('file', plan['snapshot'][0][0]), page=entry['page'])
        if audit.accepts(loc):
            audit.add(entry['text'], dict(loc, basis='page_text'))
            if entry.get('visual_check', {}).get('state') == 'resolved':
                audit.add(entry['visual_check']['note'], dict(loc, basis='visual_check'))

    expected = {}
    with db() as c:
        if body:
            for family, value in c.execute('select family,value from summary_equation where id=?', (plan_id,)):
                expected.setdefault(family, set()).add(value)
        rows = {r['n']: r for r in c.execute('select * from summary_read where id=?', (plan_id,))}
        points = c.execute('select n,point from summary_point where id=? order by n,point', (plan_id,)).fetchall()
        topics = c.execute('select * from summary_topic where id=? order by n', (plan_id,)).fetchall()
    missing = [i for i in range(plan['start_page'], plan['end_page'] + 1) if i not in rows]
    selected = {i for i, r in rows.items() if r['risk'] in (1, 2) or r['pending']}
    evidence = (cited or set(rows)) & rows.keys() if prose and not missing else set()
    # Risk pages always need a fresh check. Bound extra reads for broad citations.
    extra = sorted(evidence - selected)
    selected = sorted(selected | set(extra[:16]))
    entries = {}
    if selected:
        batch = page_reader.read(plan['target'], db=db, bulk_cues=bulk_cues, selected=selected)['pages']
        entries = dict(zip(selected, batch, strict=True))
    result = validation.review_pages(rows, entries, context, policy)
    supported = validation.supported(prose, (entries[i] for i in evidence & entries.keys()), policy) if evidence else False
    if not missing and not result['blocked']:
        for i in evidence & entries.keys():
            compare(i, entries[i])
        for pos in range(16, len(extra), 16):
            if supported and not audit.claims:
                break
            batch = page_reader.read(plan['target'], db=db, bulk_cues=bulk_cues, selected=extra[pos:pos+16])['pages']
            for i, entry in zip(extra[pos:pos+16], batch, strict=True):
                compare(i, entry)
            supported = supported or validation.supported(prose, batch, policy)
    result.update(audit.result())
    result.update(validation.section_check(topics, points, prose))
    result.update(source_overlap=supported, formula_conflicts=policy.changed_equations(expected, body),
                  unread=page_reader.collapse_ranges(missing), blocked=bool(missing or result['blocked']))
    return result
