"""Summary routing and delivery checks. Raw course material stays in its existing store."""
import json
import re
import uuid

import library3 as lib
import adaptive_summary as adaptive
import page_reader
import summary_validation as validation

MODES = {'自动判断': 'auto', '轻量直读': 'lite', '深度全量': 'balanced', '严格全图': 'strict'}


def _snapshot(target):
    documents = lib.pick(target)
    media = lib.course5.files(target)
    return documents, media, [[str(p.relative_to(lib.docs)), lib.key(p)] for p in documents + media]


def _schema(c):
    c.execute('''create table if not exists summary_point(
        id text,n integer,point text,primary key(id,n,point))''')
    c.execute('''create table if not exists summary_topic(
        id text,n integer,file text,title text,explicit integer,primary key(id,n))''')
    c.execute('''create table if not exists summary_equation(
        id text, n integer, family text, value text, primary key(id,n,family,value))''')
    c.execute('create table if not exists summary_plan(id text primary key, data text)')
    c.execute('''create table if not exists summary_read(
        id text, n integer, pending integer, risk integer, badge integer, primary key(id,n))''')


def _load(plan_id):
    with lib.db() as c:
        _schema(c)
        row = c.execute('select data from summary_plan where id=?', (plan_id,)).fetchone()
    if not row:
        raise ValueError('未知计划，请先 summary_plan')
    return json.loads(row[0])


def summary_plan(target: str, goal: str, mode: str = '', start_page: int = 1, end_page: int = 0,
                 style: dict | None = None, force_recheck: bool = False) -> dict:
    """总结第一步。默认沿用同版已核事实，用户明确要求全部重新核验时传 force_recheck=true，新建严格任务。新增要求只回查相关单元。自动模式按目标、章节、图形和公式确定处理深度，routing 为预检，实际以 full_read 的 depth、required 为准。library 定位后传相对路径和目标。本次 mode（中文或 lite/balanced/strict/auto）、style 覆盖默认。章节先定位为单文档页码。返回 plan_id，非轻量已启动 job，勿再 full_start。"""
    from study_studio import bound_style
    prefs = bound_style(target, lib.load_style())
    for k, v in (style or {}).items():
        if k not in prefs or not isinstance(v, type(lib.DEFAULT_STYLE[k])):
            raise ValueError('样式字段无效 ' + k)
        prefs[k] = v
    selected = 'strict' if force_recheck else mode or prefs['mode'] or 'auto'
    selected = MODES.get(selected, selected)
    if selected not in MODES.values() or not goal.strip():
        raise ValueError('请指定有效模式与目标')
    lib.catalog.boundaries(target)
    docs, media, snapshot = _snapshot(target)
    if not snapshot:
        raise ValueError('指定范围没有资料')
    if start_page < 1 or end_page < 0:
        raise ValueError('无效页码')
    scope = prefs['scope'].strip() or '全部内容'
    if start_page == 1 and not end_page:
        pages = re.fullmatch(r'(?:PDF\s*)?(?:p\.?|第)?\s*(\d+)(?:\s*[-~至—–]\s*(\d+))?\s*页?', scope, re.I)
        if pages:
            start_page, end_page = int(pages[1]), int(pages[2] or pages[1])
            if not end_page:
                raise ValueError('页码从 1 开始')
        elif scope not in ('全部内容', '全部', '仅重点与例题'):
            return dict(blocked=True, scope=scope, reason='先定位章节并传起止页；如仅限制输出，将筛选要求写入 goal 并显式传 style.scope=全部内容')
    limited = start_page != 1 or bool(end_page)
    if limited and (len(docs) != 1 or media):
        raise ValueError('页码范围请先定位到单份文档')
    total = sum(lib.length(p) for p in docs)
    last = end_page or total
    if docs and not 1 <= start_page <= last <= total:
        raise ValueError('页码超出文档范围')
    decision, tiers = None, None
    if selected == 'auto':
        selected, tiers, decision = adaptive.plan(lib, docs, media, start_page, last, goal)
        if _snapshot(target)[2] != snapshot:
            return dict(blocked=True, reason='预检中资料已变更，请重新规划')
    if selected == 'lite' and media:
        return dict(blocked=True, reason='轻量直读不支持音视频，请限定文档或明确改用深度全量')
    prefs['mode'] = next(k for k, v in MODES.items() if v == selected)
    if limited and scope != '仅重点与例题':
        prefs['scope'] = f'p.{start_page}-{last}'
    plan = dict(target=target, goal=goal, mode=selected, style=prefs, start_page=start_page,
                end_page=last, document_pages=total, media_files=len(media))
    if decision:
        plan['routing'] = decision
    if selected != 'lite':
        mixed = tiers if tiers and any(t != selected for t in tiers) else None
        task = lib.start_course(target, goal, selected, start_page, end_page, mixed, force_recheck=force_recheck)
        if task.get('blocked'):
            return task
        plan['job'] = task['job']
        plan['force_recheck'] = force_recheck
        plan['workflow'] = 'full_prepare 至 pending=0 → full_read analysis → required 整页 page_image → save_batch 查 retry → full_status.review 逐轮核对 → 分章 chapter_save → full_report(overview, plan_id=本次计划号) → summary_check'
    else:
        plan['workflow'] = 'read_pages(target, plan_id=计划号, start_page=起始页) 沿 next_page 至空；pending_local 等待后重读或整页核图并 save_visual_check，R3 核图后 save_visual_check；最后 summary_check'
    if selected == 'lite':
        plan['workflow'] += '；按 topic 核对章节，summary_check 的 missing_sections 需补齐或说明'
    else:
        plan['workflow'] += '；prepare 后按 full_status 只处理待办。用 full_read 的 outline 和 cards 遍历已有卡片，对照新目标核查缺口，新增要求、疑点或上下文不足只对相关单元 revisit，重新组织成品，不照搬旧报告'
        plan['workflow'] += '；depth=lite 可简记；连续推导可用共享 chapter、note 和逐页 parts；严格复核按 verify 逐项找错'
    if '来源标注' not in prefs['addons']:
        plan['workflow'] += '；出处只供内部查证，正文、图注、附录和交付用章节不要添加来源、页码、单元号或时间戳'
    if prefs['studio'].get('images') == '仅文字解释':
        plan['workflow'] += '；成品只用文字解释，不插图，内部仍按要求核图'
    plan['workflow'] += '；交付前 verify_facts(plan_id,body) 沿 next_start 分批查证，处理 review 后再 summary_check'
    plan_id = uuid.uuid4().hex
    with lib.db() as c:
        _schema(c)
        c.execute('insert into summary_plan values(?,?)', (plan_id, json.dumps(dict(plan, snapshot=snapshot))))
    return dict(plan, plan_id=plan_id, blocked=False)


def bounds(plan_id, path, start, end, seq):
    plan = _load(plan_id)
    if plan['mode'] != 'lite' or (lib.docs / plan['target']).resolve() != path:
        raise ValueError('计划与轻量读取目标不一致')
    if {str(p.relative_to(lib.docs)): h for p, _, h, _ in seq} != dict(plan['snapshot']):
        raise ValueError('资料已变更，请重新规划')
    start, end = max(start, plan['start_page']), min(end, plan['end_page'])
    if start > end:
        raise ValueError('读取范围与计划无交集')
    return start, end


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
        ids = lib.policy.equation_ids(entry['text'])
        c.executemany('insert into summary_equation values(?,?,?,?)',
                      [(plan_id, idx, k, v) for k in ids for v in ids[k]])
    c.execute('insert or replace into summary_read values(?,?,?,?,?)',
              (plan_id, idx, bool(entry.get('pending_local')), risk,
               bool(entry.get('badges')) or 'star_icon' in entry.get('cues', [])))


def _references(plan, body, units):
    first, last = plan['start_page'], plan['end_page']
    spans = []
    if last and body.strip():
        if len(plan['snapshot']) - plan['media_files'] == 1:
            spans.append((plan['snapshot'][0][0], first, last, 0))
        else:
            offset = 0
            paths = (page_reader.targets_for((lib.docs / plan['target']).resolve())
                     if units is None else lib.pick(plan['target']))
            for path in paths:
                size = lib.length(path)
                spans.append((str(path.relative_to(lib.docs)), 1, size, offset))
                offset += size
    return validation.references(body, spans, first, last, units)


def _lite(plan_id, plan, context, body, cited, prose):
    audit = validation.fact_audit(body if prose else '')

    def compare(index, entry):
        loc = dict(unit=index, file=entry.get('file', plan['snapshot'][0][0]), page=entry['page'])
        if audit.accepts(loc):
            audit.add(entry['text'], dict(loc, basis='page_text'))
            if entry.get('visual_check', {}).get('state') == 'resolved':
                audit.add(entry['visual_check']['note'], dict(loc, basis='visual_check'))

    expected = {}
    with lib.db() as c:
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
        batch = page_reader.read(plan['target'], db=lib.db, bulk_cues=lib.bulk_cues, selected=selected)['pages']
        entries = dict(zip(selected, batch, strict=True))
    result = validation.review_pages(rows, entries, context, lib.policy)
    supported = validation.supported(prose, (entries[i] for i in evidence & entries.keys()), lib.policy) if evidence else False
    if not missing and not result['blocked']:
        for i in evidence & entries.keys():
            compare(i, entries[i])
        for pos in range(16, len(extra), 16):
            if supported and not audit.claims:
                break
            batch = page_reader.read(plan['target'], db=lib.db, bulk_cues=lib.bulk_cues, selected=extra[pos:pos+16])['pages']
            for i, entry in zip(extra[pos:pos+16], batch, strict=True):
                compare(i, entry)
            supported = supported or validation.supported(prose, batch, lib.policy)
    result.update(audit.result())
    result.update(validation.section_check(topics, points, prose))
    result.update(source_overlap=supported, formula_conflicts=lib.policy.changed_equations(expected, body),
                  unread=page_reader.collapse_ranges(missing), blocked=bool(missing or result['blocked']))
    return result


def summary_check(plan_id: str, body: str = '', stars: list[str] | None = None,
                  omissions: dict[str, str] | None = None, output_format: str = '',
                  formula_context: dict[str, str] | None = None, fact_mode: str = 'auto') -> dict:
    """交付前必调。fact_mode=auto 对规则无法匹配的轻量改写自动回查，full 对全部断言执行本地语义核验，rules 仅原有规则。长文先用 verify_facts 分批。轻量公式R2在 formula_context 按页序字符串传同页消歧原文至少6字，否则核图并 save_visual_check。空正文仅查进度。传成品全文、标星原文 stars、实际输出格式 output_format（同计划）。遗漏先补，疑点内部记录页码；误报或摘要有意删减须用 omissions 按 exceptions_required 中的编号逐项说明。轻量正文需保留来源中的关键术语或公式，跨语言改写附原文短引，仅勾选来源标注时，多文件同页码用 [相对路径.pdf] p.1 或唯一单元号。fact_conflicts 列出正文与来源对照发现的冲突，按行修正，facts=unverified 表示未全面核实。仅 complete=true 可报告流程通过，不代表事实已核实。"""
    plan = _load(plan_id)
    prefs = plan['style']
    if _snapshot(plan['target'])[2] != plan['snapshot']:
        return dict(complete=False, blocked=True, reason='资料变化，请重新规划')
    report = dict(complete=False, blocked=True, mode=plan['mode'], expected_format=prefs['format'],
                  plan_id=plan_id, target=plan['target'], style=prefs, job=plan.get('job'))
    report['checks'] = dict(reading='pending', references='unchecked', relevance='unchecked', facts='unverified')
    prose = validation.prose_only(body)
    if plan['mode'] == 'lite':
        cited, invalid = _references(plan, body, None)
        report.update(_lite(plan_id, plan, formula_context or {}, body, cited, prose if not invalid else ''))
        if report['blocked']:
            return report
        validation.check_priorities(report, stars, body, cited)
    else:
        job = plan['job']
        state = lib.full_status(job)
        _, invalid = _references(plan, body, state['total'])
        pending = {k: state[k] for k in ('prepare', 'analysis', 'review') if state[k]['pending']}
        if state.get('stale_reuse'):
            return dict(report, pending=state['stale_reuse'], reason=state['action'])
        if pending or not state['brief_available']:
            return dict(report, pending=pending, reason='补齐任务并生成最终 full_report(overview)')
        if not body.strip():
            return dict(report, reason='底稿已完成，待提交最终正文验收')
        try:
            audit = lib.audit_guide(job, body, '精修讲义', stars, save=False)
        except ValueError as exc:
            return dict(report, reason=str(exc))
        report.update(audit)
        report['unresolved'] = audit['source_doubts']
    if fact_mode not in ('auto', 'rules', 'full'):
        raise ValueError('fact_mode 仅限 auto/rules/full')
    if (fact_mode == 'full' or (fact_mode == 'auto' and report.get('source_overlap') is False)) and (
            prose and not invalid and not report.get('fact_conflicts') and not report.get('formula_conflicts')
            and validation.format_matches(prefs['format'], output_format) and not lib.policy.check_typesetting(body)):
        from fact_review import atoms, run_plan
        from fact_model import identity
        if fact_mode == 'full' or identity():
            if not any(atoms(body)):
                return dict(report, blocked=True, reason='没有可核验的断言')
            batch = run_plan(plan_id, body, all_batches=True)
            if batch['blocked']:
                return dict(report, blocked=True, fact_review=batch, reason='请核对逐条证据、缺失条件和来源分歧')
            counts = batch['counts']
            if not counts.get('supported'):
                return dict(report, blocked=True, reason='只有补充知识，未核实任何原文断言')
            report['checks']['semantic'] = counts
            if plan['mode'] == 'lite' and counts.get('supported'):
                report['source_overlap'] = True
    return validation.finish(report, plan, body, stars, output_format, omissions, invalid, prose, lib.policy)
