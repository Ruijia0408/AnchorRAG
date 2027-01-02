"""Deep task reads, image receipts and local checks."""
from __future__ import annotations

import io
import json
import re

from PIL import Image
from mcp.server.mcpserver import Image as Picture

import adaptive_summary as adaptive
import course5
from course_review import _RE_CONTINUATION
from course_store import manifest, get_unit
from pages3 import Batch, display, extract, packed, store, visual
import policy
import rounds
from source import atomic
import structure
import summary_validation as validation
import usage3


_RE_CHAP_START = re.compile(r'^(第.{1,8}[章篇]|Chapter +[0-9])', re.I)


def meter(c, j: str, packet) -> None:
    text = packed(packet).decode('utf-8')
    usage3.record(c, j, content=text)
    c.execute('insert into meter values(?,?,0,0)', (j, len(text)))


def full_read(job: str, start: int, amount: int = 6, stage: str = 'analysis', *, db, source_path) -> dict:
    if stage not in ('analysis', 'review', 'source', 'outline', 'cards', 'brief', 'connections'):
        raise ValueError('stage')
    out = []
    next_n = None
    chars = 0
    with db() as c:
        m = manifest(c, job)
        if start < 1:
            raise ValueError('单元从 1 开始')
        if stage in ('brief', 'connections'):
            result = course5.brief(c, m, start, amount, stage)
            meter(c, job, result)
            return result

        depths = dict(c.execute('select n,tier from summary_depth where j=?', (job,)))
        clip_cache: dict = {}
        max_items = min(40 if stage == 'outline' else 12, max(amount, 1))
        for r in c.execute('select * from unit where j=? and n>=? order by n', (job, start)):
            n = r['n']
            if stage == 'analysis' and (r['card'] or r['alias']):
                continue
            if stage == 'review' and (not r['card'] or not r['review'] or r['checked']):
                continue
            if stage == 'analysis' and out and r['uid'] and r['route'] == 'text' and not r['alias']:
                body = rounds.extract(c, r['uid']).lstrip('- ') or extract(source_path(r), r['page'])['text']
                if _RE_CHAP_START.match(body):
                    next_n = n
                    break
            if not r['uid'] or len(out) >= max_items or chars >= 11000:
                next_n = n
                break
            p = source_path(r)
            if r['route'] == 'media':
                item = course5.media_item(c, r, course5.clip(c, r, clip_cache), stage)
                out.append(item)
                chars += len(packed(item).decode('utf-8'))
                continue

            item: dict = {'unit': n, 'file': r['name'], 'page': r['page']}
            depth = depths.get(n, m['mode'])
            if depths:
                item['depth'] = depth
                if depth == 'lite' and stage == 'analysis':
                    item['compact'] = '普通正文可只交 unit 和 summary（一句实质要点）；公式、例题或疑点交完整卡'
            if depth == 'strict':
                adaptive.review_task(item, stage)
            saved_card = json.loads(r['card']) if r['card'] else None
            if stage in ('outline', 'cards'):
                item.update(duplicate=r['alias'], topics=saved_card['points'] if saved_card else [])
                if stage == 'cards' and saved_card:
                    item['card'] = saved_card
                elif r['reuse'] and saved_card:
                    item['cached'] = saved_card['note']
                if saved_card and saved_card['doubts']:
                    item['doubts'] = saved_card['doubts']
            else:
                info = extract(p, r['page'])
                if stage == 'review' and depth == 'strict' and saved_card:
                    comparison = validation.fact_audit('\n'.join([saved_card['note'], *saved_card['points']]))
                    if not info.get('bad') and info['text']:
                        comparison.add(info['text'], dict(unit=n, file=r['name'], page=r['page']))
                    item['cross_check'] = comparison.result()
                    item['cross_check']['formula_conflicts'] = policy.changed_equations(
                        policy.equation_ids(info['text']), '\n'.join(saved_card['formulas']))
                if r['page'] > 1 and _RE_CONTINUATION.search(info['text']):
                    # A navigation hint, not proof that the antecedent is on that page.
                    prior = c.execute(
                        'select n from unit where j=? and n=? and name=? and h=? and page=?',
                        (job, n-1, r['name'], r['h'], r['page']-1),
                    ).fetchone()
                    if prior:
                        item['previous_unit'] = prior[0]
                if stage == 'source' or r['route'] == 'text':
                    item['text'] = info['text']
                elif r['route'] == 'image':
                    item['required'] = 'page_image'
                    if info['extra']:
                        item['notes'] = info['extra']
                    if '抽检' in r['why'] and stage == 'review':
                        item['compare'] = rounds.extract(c, r['uid']) or info['text']

                if stage in ('analysis', 'source') or (stage == 'review' and r['route'] == 'text'):
                    vis = structure.details(c, r['uid'])
                    if vis and vis['body']:
                        if stage == 'analysis' and '两轮文字或顺序有差异' in r['why']:
                            diff = rounds.difference(c, r['uid'], vis)
                            if diff:
                                item['compare_excerpt'] = diff
                        marks = rounds.tags(c, r['uid'], vis)
                        if marks:
                            item['color_emphasis'] = marks
                        if not info['native'] or rounds.prose(info['native']) == rounds.prose(vis['body']):
                            item.pop('text', None)
                            if info['extra']:
                                item['notes'] = info['extra']
                        item['verified_outline' if vis['state'] == 'verified' else 'candidate_outline'] = vis['body']
                match = re.search('公式等级(R[0-3])', r['why'] or '')
                if match:
                    item['formula_level'] = match[1]
                    if match[1] == 'R2' and r['route'] == 'text' and visual(p):
                        item['formula_context'] = 'reason 填同页消歧原文至少6字；依据不足先 page_image，仍不明标 doubts'
                if r['why']:
                    item['why'] = r['why']
                if r['alias']:
                    item['same_as'] = r['alias']
                if stage in ('review', 'source') and saved_card:
                    item['saved'] = saved_card
                if stage != 'source':
                    c.execute('update unit set seen=? where j=? and n=?', (2 if stage == 'review' else 1, job, n))
            out.append(item)
            chars += len(packed(item).decode('utf-8'))

        result = {'units': out, 'next': next_n}
        meter(c, job, result)
        return result


def page_image(job: str, unit: int, region: list[float] | None = None, focus: bool = False, original: bool = False, *, db, source_path, get_unit, visual) -> Picture:
    with db() as c:
        r = get_unit(c, job, unit)
        p = source_path(r)
        if not visual(p):
            raise ValueError('文字段请用 full_read')
        if region is not None:
            from pages3 import region_image
            data = region_image(p,r['page'],region)
            if source_path(r)!=p:
                raise ValueError('原件已经变化，请重新核对')
        else:
            data = display(p, r['page'], 3600 if original else 2200)
        with Image.open(io.BytesIO(data)) as im:
            if region is None:
                c.execute('update unit set picture=case when card is null then 1 else 2 end where j=? and n=?', (job, unit))
            usage3.record(c, job, image=im)
            c.execute('insert into meter values(?,0,1,?)', (job, im.width * im.height))
        return Picture(data=data, format='png')


def local_check(job: str, unit: int, *, db, source_path) -> dict:
    import vision_session
    vision_session.shutdown()
    with db() as c, Batch() as batch:
        r = get_unit(c, job, unit)
        if r['route'] == 'media':
            return course5.media_item(c, r, course5.clip(c, r, {}), 'source')
        p = source_path(r)
        page_no = r['page']
        obj = extract(p, page_no)
        if not obj['visual']:
            raise ValueError('仅支持图片页')
        hint_path = store / f'{obj["uid"]}.hint'
        if not hint_path.exists():
            hint = batch.qwen(display(p, page_no, 1400), True)
            if hint:
                atomic(hint_path, hint.encode('utf-8'))
        unverified = hint_path.read_text('utf-8') if hint_path.exists() else None
        ans = {
            'check_numbers_negation': bool(usage3.is_course(p) and unverified is not None and usage3.watch(obj['text'], unverified)),
            'unverified': unverified,
            'errors': batch.errors,
        }
        vis = structure.details(c, r['uid'])
        if vis:
            ans['local_outline'] = vis
        meter(c, job, ans)
        return ans
