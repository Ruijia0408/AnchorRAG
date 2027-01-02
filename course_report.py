"""Chapter boundaries, progress export, final coverage and guide checks."""
from __future__ import annotations

import collections
from dataclasses import dataclass
import json
import re
import time

import course5
from course_store import get_unit, manifest, stale_reuse
from pages3 import extract, packed, visual
import policy
from source import atomic
import structure
import summary_validation as validation


def chapter_save(job: str, first: int, last: int, title: str, body: str, *, db) -> dict:
    with db() as c:
        manifest(c, job)
        get_unit(c, job, first)
        get_unit(c, job, last)
        if first > last or not title.strip() or not body.strip():
            raise ValueError('章节范围或正文错误')
        if c.execute(
            'select 1 from chapter where j=? and first<>? and last>=? and first<=?',
            (job, first, first, last),
        ).fetchone():
            raise ValueError('范围重叠')
        c.execute('insert or replace into chapter values(?,?,?,?,?)', (job, first, last, title, body))
    return {'saved': title}


def _report_style(c, j, plan_id, *, load_style):
    from course_styles import bound_style
    if c.execute("select 1 from sqlite_master where type='table' and name='summary_plan'").fetchone():
        if plan_id:
            row = c.execute('select data from summary_plan where id=?', (plan_id,)).fetchone()
        else:
            row = c.execute("select data from summary_plan where json_extract(data,'$.job')=? "
                            "order by rowid desc limit 1", (j['id'],)).fetchone()
        if row:
            plan = json.loads(row[0])
            if plan.get('job') == j['id']:
                return plan['style']
    if plan_id:
        raise ValueError('归纳计划与当前任务不匹配')
    return bound_style(j['scope'], load_style())


@dataclass(frozen=True)
class Coverage:
    missing: list[int]
    uncertain: list[str]
    points: dict[str, list[str]]
    formulas: dict[str, list[str]]
    detail: list[str]
    aliases: list[str]
    key_pages: list[dict]
    lessons: list[str]
    gaps: list[int]


def collect_coverage(rows, sections, clips, *, source_path, bulk_cues, show_sources):
    """Resolve originals once, then account for each unit including aliases and media risks."""
    missing = []
    uncertain = []
    points = collections.defaultdict(list)
    formulas = collections.defaultdict(list)
    detail = []
    aliases = []
    covered: set[int] = set()
    key_pages = []

    pages_by_file = collections.defaultdict(list)
    row_paths = {}
    for r in rows:
        p = source_path(r)
        row_paths[r['n']] = p
        if r['route'] != 'media':
            pages_by_file[p].append(r['page'])
    cues_map = {p: bulk_cues(p, sorted(set(pgs))) for p, pgs in pages_by_file.items()}

    for r in rows:
        n = r['n']
        p = row_paths[n]
        ref = f"{r['name']} · {'页' if visual(p) else '段'} {r['page']}"
        if n in clips:
            ref = f"{r['name']} · {course5.interval(clips[n])}"
            if clips[n]['risks']:
                uncertain.append(f"- 单元 {n} · 本地记录提示 {clips[n]['risks']}")
        a = rows[r['alias'] - 1] if r['alias'] else r
        if not a['card'] or (a['review'] and not a['checked']):
            missing.append(n)
        if r['alias']:
            aliases.append(f"- {n} · {ref} → 单元 {r['alias']}")
            continue
        if not r['card']:
            continue

        card = json.loads(r['card'])
        if card['doubts']:
            uncertain.append(f"- 单元 {n} · {card['doubts']}")
        for k in card['points']:
            points[k].append(str(n))
        for k in card['formulas']:
            formulas[k].append(str(n))

        cue = cues_map.get(p, {}).get(r['page'], {})
        anchor_reasons = []
        if 'pure_image' in cue.get('flags', []):
            anchor_reasons.append('pure_image')
        if cue.get('badges'):
            anchor_reasons.append('badge:' + ','.join(cue['badges']))
        if card['formulas']:
            anchor_reasons.append('formula')
        if card['doubts']:
            anchor_reasons.append('doubts')
        if anchor_reasons:
            key_pages.append({'unit': n, 'file': r['name'], 'page': r['page'], 'reasons': anchor_reasons})

        marker = (
            '复用已核事实' if r['reuse']
            else '已复核' if (r['checked'] and r['review'])
            else '原图已核' if (r['checked'] and r['route'] == 'image')
            else '待复核' if r['review']
            else '单次分析'
        )
        if n in clips:
            marker = f'本地音画记录 · {marker}'
        if show_sources:
            detail.append(f'### {n} · {ref} · {marker}')
        detail.extend([card['chapter'], card['note']])
        if card['links']:
            detail.append('关联概念　' + '、'.join(card['links']))
        if show_sources and card['reason']:
            detail.append(card['reason'])

    lessons = []
    for row in sections:
        lessons.extend([f"## {row['title']}", row['body']])
        if show_sources:
            lessons.append(f"来源单元 {row['first']}–{row['last']}")
        covered.update(range(row['first'], row['last'] + 1))
    gaps = sorted(set(range(1, len(rows) + 1)) - covered) if sections else []
    return Coverage(missing, uncertain, points, formulas, detail, aliases, key_pages, lessons, gaps)


def render_report(j, overview, rows, sections, clips, coverage, *, show_sources, confirmed, cross):
    """Format validated evidence without opening a database or writing files."""
    lines = [f"# {j['goal']}", overview]
    if show_sources:
        lines.append(f"共 {len(rows)} 个来源单元，合并重复内容 {len(coverage.aliases)} 处，沿用历史卡片 {sum(r['reuse'] for r in rows)} 张，待核对疑点 {len(coverage.uncertain)}。")
    if coverage.missing:
        lines.append('未完成单元　' + ','.join(map(str, coverage.missing)))
    lines.extend(coverage.lessons)
    if confirmed:
        lines.extend([
            '## 跨章节归纳与来源' if show_sources else '## 跨章节归纳',
            *(
                x['claim'] + '\n\n' + '；'.join(f'单元 {n} · {v}' for n, v in zip(x['units'], x['sources']))
                if show_sources else x['claim'] for x in confirmed
            ),
        ])
    if show_sources and cross:
        lines.extend([
            '## 跨章节或文件的共同概念（候选）',
            *(f"- {x['term']} · 单元 " + ', '.join(map(str, x['units'])) for x in cross),
        ])
    if clips:
        lines.append('音视频按本地数据库时间轴归纳，时间为分段或关键帧采样点，未逐帧核验。')
    if coverage.uncertain:
        lines.append('## 待核对')
        lines.extend(v if show_sources else re.sub(r'^- 单元 \d+ · ', '- ', v) for v in coverage.uncertain)
    for label, idx in (('知识点索引', coverage.points), ('公式与适用条件', coverage.formulas)):
        if idx:
            lines.extend([f'## {label}', *(f"- {k}　〔单元 {', '.join(v)}〕" if show_sources else f"- {k}" for k, v in idx.items())])
    if show_sources or not sections:
        lines.extend(['## 逐页分析与来源' if show_sources else '## 详细讲解', *coverage.detail])
    if show_sources and coverage.aliases:
        lines.extend(['## 重复页来源', *coverage.aliases])

    return '\n\n'.join(x for x in lines if x)


def full_report(job: str, overview: str = '', relations: list[dict] | None = None, plan_id: str = '',
                *, db, source_path, jobs, bulk_cues, load_style) -> dict:
    with db() as c:
        j = manifest(c, job)
        is_final = bool(overview.strip())
        style = _report_style(c, j, plan_id, load_style=load_style)
        show_sources = not is_final or '来源标注' in style['addons']
        if relations is not None and not is_final:
            raise ValueError('关联需随最终综述保存')
        if is_final:
            course5.validate(c, j)
            stale = stale_reuse(c, job)
            if stale:
                return dict(blocked=True, pending=stale, reason='来源卡片已更新，请对这些单元 revisit 重新核验')

        clips = {r['n']: r for r in c.execute('select * from course_clip where j=?', (job,))}
        rows = c.execute('select * from unit where j=? order by n', (job,)).fetchall()
        sections = c.execute('select * from chapter where j=? order by first', (job,)).fetchall()

        coverage = collect_coverage(rows, sections, clips, source_path=source_path,
                                    bulk_cues=bulk_cues, show_sources=show_sources)
        if is_final and (coverage.missing or coverage.gaps):
            return {'blocked': True, 'pending': coverage.missing, 'chapter_gaps': coverage.gaps}

        confirmed = course5.relation_data(c, job, relations) if is_final else []
        cross = course5.connections(c, job)
        content = render_report(j, overview, rows, sections, clips, coverage,
                                show_sources=show_sources, confirmed=confirmed, cross=cross)
        if is_final:
            issue = validation.output_issue(style, content)
            if issue:
                return dict(blocked=True, reason=issue, pending=coverage.missing, chapter_gaps=coverage.gaps)
        folder = jobs / job
        folder.mkdir(exist_ok=True)
        path = folder / ('报告.md' if is_final else '进度.md')
        if is_final and path.exists():
            atomic(folder / f'历史-{time.time_ns()}.md', path.read_bytes())
        atomic(path, content.encode('utf-8'))

        audit_doc = {
            'job': job, 'pending': coverage.missing, 'chapter_gaps': coverage.gaps, 'points': coverage.points,
            'formulas': coverage.formulas, 'doubts': coverage.uncertain, 'aliases': coverage.aliases, 'key_pages': coverage.key_pages,
            'media': course5.coverage(c, job), 'relations': confirmed, 'connections': cross,
            'clips': [dict(x) for x in clips.values()],
            'reuse_origins': [dict(x) for x in c.execute(
                'select o.n,o.source_job,o.source_unit from reuse_origin o join unit u on u.j=o.j and u.n=o.n '
                'where o.j=? and u.reuse=1 order by o.n', (job,))],
        }
        if is_final:
            course5.remember(c, job, overview, confirmed)
            audit_doc['signature'] = course5.signature(c, job)
        atomic(folder / ('覆盖检查.json' if is_final else '进度检查.json'), packed(audit_doc))
        return {
            'path': str(path), 'pending': coverage.missing, 'chapter_gaps': coverage.gaps,
            'unique_points': len(coverage.points), 'formulas': len(coverage.formulas),
            'doubts': len(coverage.uncertain), 'key_pages': len(coverage.key_pages),
            'final': is_final, 'output_style': style,
        }


def audit_guide(job, body, kind, stars, *, save, db, source_path, jobs):
    if kind not in ('精修讲义', '结构速查') or not body.strip():
        raise ValueError('kind 仅限 精修讲义 或 结构速查，且正文不能为空')
    with db() as c:
        manifest(c, job)
    folder = jobs / job
    audit_file = folder / '覆盖检查.json'
    if not audit_file.is_file():
        raise ValueError('请先执行第一段 full_report 生成事实底座与覆盖检查.json')
    audit_data = json.loads(audit_file.read_text('utf-8'))
    facts = validation.fact_audit(body)
    with db() as c:
        if audit_data.get('signature') != course5.signature(c, job):
            raise ValueError('底稿缺少当前签名或已变更，请重新生成最终 full_report')
        for row in c.execute('select * from unit where j=?', (job,)):
            path = source_path(row)
            loc = dict(unit=row['n'], file=row['name'], page=row['page'])
            if not facts.accepts(loc):
                continue
            if row['route'] == 'text':
                info = structure.evidence(c, row['uid']) or extract(path, row['page'], index_db=c)
                if info.get('text') and not info.get('bad'):
                    facts.add(info['text'], dict(loc, basis='page_text'))
                    continue
            # Scanned and media units have no reliable native text. Label the
            # reviewed card explicitly so it cannot be mistaken for raw evidence.
            card = json.loads(row['card']) if row['card'] else {}
            facts.add('\n'.join(card.get('points', [])), dict(loc, basis='card'))
    if audit_data.get('pending') or audit_data.get('chapter_gaps'):
        raise ValueError('第一段事实底座尚有未完成单元或章节缺口，请先补齐')

    check_report = validation.audit_guide(job, body, kind, stars, audit_data, policy, save=save)
    check_report.update(facts.result())
    if save and check_report['fact_conflicts']:
        first = check_report['fact_conflicts'][0]
        raise ValueError(f"讲义第{first['line']}行与单元{first['source']['unit']}冲突，"
                         f"来源为 {first['expected']}，正文为 {first['actual']}")
    path = folder / f'{kind}.md'
    if not save:
        return check_report
    if path.exists():
        atomic(folder / f'历史-{kind}-{time.time_ns()}.md', path.read_bytes())
    atomic(path, body.encode('utf-8'))
    atomic(folder / f'{kind}-核查.json', packed(check_report))
    return {'path': str(path), **check_report}
