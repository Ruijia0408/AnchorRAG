"""Create or resume a course, then prepare pending units incrementally."""
from __future__ import annotations

import time
import uuid

from dbcore import table_exists
import catalog
import course5
from course_review import _RE_CONTINUATION
from course_store import manifest, reviewed_pages, _use_review
from pages3 import Batch, extract, first_pass, length, mathpat, packed, sha
import policy
import rounds
from source import key
import structure


def start_course(scope, goal, mode, start_page, end_page, tiers=None, force_recheck=False,
                 *, db, docs, pick, load_style, full_status):
    if force_recheck:
        mode, tiers = 'strict', None
    if not mode:
        saved = load_style()['mode']
        if saved == '轻量直读':
            raise ValueError('已预设轻量直读，请用 summary_plan 或明确指定全量模式')
        mode = 'strict' if saved == '严格全图' else 'balanced'
    if mode not in ('balanced', 'strict') or not goal.strip():
        raise ValueError('mode/goal')
    catalog.boundaries(scope)
    rows = []
    documents = pick(scope)
    with db() as c:
        clips, blocks, waiting = course5.build(c, scope, documents)
    if waiting:
        return {'blocked': True, 'pending_local': waiting, 'reason': '请等待本地索引完成，当前未建立部分任务'}

    for p in documents:
        h = key(p)
        k = length(p)
        if not k:
            raise ValueError('空文档或加密文档 ' + p.name)
        rel_name = str(p.relative_to(docs))
        rows.extend((rel_name, h, i) for i in range(1, k + 1))
    if start_page != 1 or end_page:
        if clips or len(documents) != 1 or not 1 <= start_page <= (end_page or len(rows)) <= len(rows):
            raise ValueError('请限定单文档的有效页码区间')
        rows = rows[start_page - 1:end_page or None]
    rows.extend(clips)
    if not rows:
        raise ValueError('指定范围没有支持的文件')

    clean_goal = goal.strip()
    identity: list = [clean_goal, mode, rows]
    if tiers:
        if len(tiers) != len(rows) - len(clips):
            raise ValueError('资料范围已变化，请重新规划')
        identity.append(['adaptive-v1', tiers])
    if blocks:
        identity.extend([scope, [x['uid'] for x in blocks.values()]])
    if force_recheck:
        identity.append(['fresh', uuid.uuid4().hex])
    j = sha(packed(identity))[:20]

    with db() as c:
        c.execute('insert or ignore into job values(?,?,?,?,?)', (j, clean_goal, mode, scope, int(time.time())))
        c.executemany(
            'insert or ignore into unit(j,n,name,h,page) values(?,?,?,?,?)',
            [(j, n, *v) for n, v in enumerate(rows, 1)],
        )
        if force_recheck:
            c.execute('insert into fresh_job values(?)', (j,))
        if tiers:
            c.executemany('insert or ignore into summary_depth values(?,?,?)',
                          [(j, i, tier) for i, tier in enumerate(tiers, 1)])
        if blocks:
            course5.attach(c, j, clean_goal, mode, scope, rows, blocks)

    answer = full_status(j)
    if not answer['brief_available']:
        with db() as c:
            answer['local_chapters'] = rounds.guide(c, scope)
    answer['output_style'] = load_style()
    return answer


def full_prepare(job: str, amount: int = 24, allow_image_fallback: bool = False, *, db, source_path, full_status) -> dict:
    import vision_session
    vision_session.shutdown()
    with db() as c, Batch() as batch:
        m = manifest(c, job)
        depths = dict(c.execute('select n,tier from summary_depth where j=?', (job,)))
        rows = c.execute(
            'select * from unit where j=? and uid is null order by n limit ?',
            (job, min(80, max(1, amount))),
        ).fetchall()
        fresh = c.execute('select 1 from fresh_job where j=?', (job,)).fetchone()
        scope_rows = [tuple(x) for x in c.execute('select name,h,page from unit where j=? order by n', (job,))]
        prior_pages = {} if fresh or not rows else reviewed_pages(c, scope_rows, job)
        started = time.monotonic()
        blocked = ''

        for r in rows:
            if time.monotonic() - started > 55:
                break
            p = source_path(r)
            obj = extract(p, r['page'])
            uid, n = obj['uid'], r['n']
            strict = m['mode'] == 'strict' or depths.get(n) == 'strict'
            continuation = bool(_RE_CONTINUATION.search(obj['text']))
            prior = prior_pages.get((r['name'], r['h'], r['page']))
            if prior and (uid != prior.row['uid'] or (continuation and not prior.same_scope)):
                prior = None
            if (prior and (prior.strict or (not strict and prior.image_checked))
                    and (not obj['visual'] or prior.row['route'] == 'image')):
                _use_review(c, r, prior.row, obj)
                continue
            alias_row = None if strict or continuation else c.execute(
                'select n from unit where j=? and uid=? and alias is null order by n limit 1',
                (job, uid),
            ).fetchone()
            alias = alias_row[0] if alias_row else None
            rev = 0

            if alias and depths.get(alias) != depths.get(n):
                alias = None
            if alias:
                route = 'duplicate'
                reasons = [f'同内容，沿用 {alias}']
            else:
                visual, check = rounds.preferred(c, uid)
                if not strict and policy.decide(c, p, r['page'], obj, visual, check)['action'] == 'local':
                    if not batch.port and 'qwen' not in batch.failed:
                        try:
                            from device_load import gpu

                            if gpu()[1] < (7150 if batch.model == '9B' else 4700):
                                if not allow_image_fallback:
                                    blocked = '当前可用显存不足，已保留进度。等待本地复查或显存释放后，用同一任务号继续。'
                                    break
                                batch.failed.add('qwen')
                                batch.errors.append('显存不足，待核页改用原图')
                        except ImportError:
                            pass
                    if 'qwen' not in batch.failed:
                        if not visual:
                            try:
                                import retrieval_runtime

                                body = first_pass(p, r['page'], uid, batch)
                                if body:
                                    source_path(r)
                                    if not table_exists(c, 'outline'):
                                        structure.schema(c)
                                    with c:
                                        structure.remember(c, p, r['h'], r['page'], obj)
                                    structure.store(c, p, r['h'], r['page'], uid, body, retrieval_runtime.vector, lambda: None, model=f'Qwen3.5-{batch.model}/v6')
                                    visual, check = rounds.preferred(c, uid)
                            except ValueError as exc:
                                batch.errors.append(str(exc))
                        if visual and visual['state'] == 'candidate' and policy.decide(c, p, r['page'], obj, visual, check)['action'] == 'local':
                            source_path(r)
                            try:
                                rounds.review_page(c, batch, uid, p, r['page'], visual, ev=obj)
                            except RuntimeError as exc:
                                batch.failed.add('qwen')
                                batch.errors.append(str(exc))
                            check = rounds.audit(c, uid)
                            if not check and not batch.errors:
                                batch.errors.append('独立复查无输出，改用原图')
                    if not allow_image_fallback and 'qwen' in batch.failed:
                        err = batch.errors[-1] if batch.errors else '本地模型不可用'
                        if '长度上限' in err or '400' in err:
                            batch.failed.discard('qwen')
                        else:
                            blocked = '千问暂不可用，已保留进度。' + err[:150]
                            break

                dec = policy.decide(c, p, r['page'], obj, visual, check, strict=strict)
                if dec['action'] == 'local' and not allow_image_fallback:
                    blocked = '待本地核验，保留进度。' + dec['reason']
                    break
                route = 'text' if dec['action'] == 'text' else 'image'
                if depths.get(n) == 'lite' and (route == 'image' or dec.get('formula_level') or continuation):
                    c.execute("update summary_depth set tier='balanced' where j=? and n=?", (job, n))
                    depths[n] = 'balanced'
                rev = int(strict or route == 'image' or (not obj['visual'] and bool(mathpat.search(obj['text']))))
                reasons = [dec['reason'] or dec['basis']]
                if obj['ph']:
                    ph_int = int(obj['ph'], 16)
                    for old in c.execute('select n,ph from unit where j=? and ph!="" and n<? order by n desc limit 30', (job, n)):
                        if (ph_int ^ int(old['ph'], 16)).bit_count() <= 4:
                            reasons.append(f'相似页 {old["n"]}，检查增量')
                            break
                if (
                    not strict
                    and route == 'image'
                    and visual
                    and not obj.get('bad')
                    and not obj.get('error')
                    and not mathpat.search(visual['body'])
                    and not any('相似页' in x for x in reasons)
                    and (rounds.structure_only(c, uid, visual, check) or rounds.minor_wording(c, uid, visual, check))
                ):
                    rev = 0
                    reasons.append('对照整图核实差异，仍有疑点请写入 doubts')
                if dec.get('formula_level'):
                    reasons.append('公式等级' + dec['formula_level'])
                if continuation:
                    reasons.append('依赖前文，独立核对适用条件')
                if not strict and not continuation and route == 'text' and '抽检' not in reasons and dec.get('formula_level') != 'R2':
                    if prior and prior.row['route']=='text':
                        _use_review(c, r, prior.row, obj)
                        continue

            c.execute(
                'update unit set uid=?,ph=?,alias=?,route=?,why=?,review=?,card=null,checked=0,reuse=0 where j=? and n=? and uid is null',
                (uid, obj['ph'], alias, route, '；'.join(reasons), rev, job, n),
            )
            c.commit()

    result = dict(full_status(job), fallback=batch.errors)
    if blocked:
        result.update(blocked=True, reason=blocked, retry_after_seconds=60)
    return result
