"""Summary acceptance rules. No database, model loading or file access."""
import re

import fact_check

_RE_STRIP_PREFIX = re.compile(
    r'^(?:[一二三四五六七八九十]+、|\d+[.、]|[①②③④⑤⑥⑦⑧⑨⑩]|'
    r'(?:出处与原文|核心观点|核心论断|本质揭露|原则界定|典范案例|典籍依据|典籍原文|地位|关系|路径|特征|表现|虚伪性表现|道与德的关系|全章结构|全章主旨|三大着力点|修德第三层次)[①②③④⑤⑥⑦⑧⑨⑩\d—\-：:]*)+'
)
_RE_CITED_PAGE = re.compile(
    r'(?:(?<![A-Za-z])[pP]\.?\s*|第\s*(?=\d+(?:\s*[-–—~～至]\s*(?:第\s*)?\d+)?\s*[页段])|单元\s*|[页段]\s*)'
    r'(\d+)(?:\s*[页段]?\s*[-–—~～至]\s*(?:[pP]\.?\s*|第\s*|单元\s*|[页段]\s*)?(\d+))?'
)


def _norm_text(s: str) -> str:
    return re.sub(r'[\W_]+', '', s).casefold()


def _bigrams(s: str) -> set[str]:
    t = _norm_text(s)
    if len(t) >= 2:
        return {t[i:i + 2] for i in range(len(t) - 1)}
    return {t} if t else set()


def _strip_prefix(s: str) -> str:
    return _RE_STRIP_PREFIX.sub('', s).strip()


_FILE = re.compile(r'\[([^\]\r\n]{1,512}\.[^\]\r\n]{1,16})\][ \t]*(?=(?:[pP]\.?|第|单元|页|段)\s*\d)')


def _path(value):
    return value.replace('\\', '/').casefold()


def _named_ranges(body):
    # Mask filenames before scanning so that e.g. p99.pdf is not itself a citation.
    names = {m.end(): m[1] for m in _FILE.finditer(body)}
    if names:
        body = _FILE.sub(lambda m: ' ' * len(m[0]), body)
    for match in _RE_CITED_PAGE.finditer(body):
        start, end = match.groups()
        if max(len(start), len(end or '')) > 10:
            a = b = 0
        else:
            a, b = int(start), int(end or start)
        yield names.get(match.start(), ''), match[0].startswith('单元'), a, b, match[0][:60]


def citation_ranges(body):
    """Compatibility iterator for page and unit ranges without file labels."""
    for _, unit, first, last, label in _named_ranges(body):
        yield unit, first, last, label


def _matches(path, name):
    return not name or _path(path) == _path(name) or _path(path).endswith('/' + _path(name))


def references(body, spans, first, last, units=None, unit_matches=None):
    """Spans contain (relative path, first page, last page, global offset)."""
    cited, invalid = set(), []
    for name, unit, a, b, label in _named_ranges(body):
        if unit:
            lo, hi = (1, units) if units is not None else (first, last)
            valid = lo <= a <= b <= hi
            if valid and name:
                if units is None:
                    valid = any(_matches(path, name) and low + shift <= a <= b <= high + shift
                                for path, low, high, shift in spans)
                else:
                    valid = bool(unit_matches and unit_matches(name, a, b))
            offset = 0
        else:
            candidates = [(path, offset) for path, lo, hi, offset in spans
                          if lo <= a <= b <= hi and _matches(path, name)]
            valid = len(candidates) == 1
            if valid:
                _, offset = candidates[0]
        if not valid:
            invalid.append(f'[{name}] {label}' if name else label)
        elif units is None:
            cited.update(range(offset+a, offset+b+1))
    return cited, invalid


def prose_only(body):
    stripped = _FILE.sub(' ', body)
    return _RE_CITED_PAGE.sub(' ', stripped).strip()


_FACT_REF = re.compile(_RE_CITED_PAGE.pattern + r'(?:[页段])?')


def fact_lines(body):
    """Keep shared trailing citations, but bind separately cited sentences locally."""
    for i, line in enumerate(body.splitlines(), 1):
        refs = tuple(_named_ranges(line))
        clean = _FACT_REF.sub(' ', _FILE.sub(' ', line))
        if len(refs) < 2:
            yield i, clean, refs
            continue
        # Mask punctuation inside references without changing character offsets.
        masked = _FILE.sub(lambda m: ' ' * len(m[0]), line)
        masked = _FACT_REF.sub(lambda m: ' ' * len(m[0]), masked)
        parts = []
        start = 0
        for end in [m.end() for m in re.finditer(r'[。！？；;!?]|\.(?=\s|$)', masked)] + [len(line)]:
            text = masked[start:end]
            local = tuple(_named_ranges(line[start:end]))
            if _norm_text(text):
                parts.append((text, local))
            elif local and parts:
                parts[-1] = (parts[-1][0], parts[-1][1] + local)
            start = end
        if sum(bool(local) for _, local in parts) < 2:
            yield i, clean, refs
        else:
            for text, local in parts:
                yield i, text, local


def fact_audit(body):
    return fact_check.Audit(fact_lines(body))


def _terms(text):
    words = set(re.findall(r'[a-z]{3,}', text.casefold()))
    words.difference_update('the and are was were for from this that with which have has its not but can into'.split())
    for run in re.findall(r'[\u3400-\u9fff]{2,}', text):
        words.update(run[i:i+2] for i in range(len(run)-1))
    return words - {'的关', '关系', '内容', '知识', '介绍', '重点', '主要', '本章', '本节', '以及', '可以', '通过'}


def supported(body, entries, policy):
    # A minimum evidence check, not a semantic or factual guarantee.
    words = _terms(body)
    equations = policy.equations(body)
    for entry in entries:
        source = '\n'.join((entry['text'], entry.get('notes') or '',
                            entry.get('visual_check', {}).get('note') or ''))
        if equations and equations & policy.equations(source):
            return True
        common = words & _terms(source)
        if len(common) >= 2 and (len(common) >= 4 or len(common) * 5 >= len(words)):
            return True
    return False


def audit_guide(job, body, kind, stars, audit_data, policy, *, save):
    norm_body = _norm_text(body)
    body_bg = _bigrams(body)

    def _is_covered(item: str, strict: bool = False) -> bool:
        raw = item.strip()
        if not raw:
            return True
        nraw = _norm_text(raw)
        if nraw and nraw in norm_body:
            return True
        head = _norm_text(_strip_prefix(re.split(r'[：:]', raw, 1)[0]))
        if not strict and len(head) >= 3 and head in norm_body:
            return True
        bg = _bigrams(_strip_prefix(raw))
        if not bg:
            return True
        return len(bg & body_bg) / len(bg) >= (0.75 if strict else 0.50)

    all_points = list(audit_data.get('points', {}).keys())
    all_formulas = list(audit_data.get('formulas', {}).keys())
    missing_points = [p for p in all_points if not _is_covered(p, False)]
    actual = policy.equations(body)
    missing_formulas = []
    for formula in all_formulas:
        expected = policy.equations(formula)
        if not (expected <= actual if expected else _is_covered(formula, True)):
            missing_formulas.append(formula)
    known = policy.equation_ids('\n'.join(all_formulas))
    conflicts = policy.changed_equations(known, body)
    if save and conflicts:
        raise ValueError('讲义与知识卡的公式符号冲突，请核对：' + '、'.join(conflicts[:5]))
    star_list = [s.strip() for s in (stars or []) if s and s.strip()]
    missing_stars = [s for s in star_list if not _is_covered(s, False)]
    key_pages = audit_data.get('key_pages', [])
    references = list(_named_ranges(body))
    missing_anchors = [
        kp for kp in key_pages
        if not any((unit or _matches(kp.get('file', ''), name)) and 0 < a <= (kp.get('unit' if unit else 'page') or 0) <= b
                   for name, unit, a, b, _ in references)
    ]

    return {
        'job': job, 'kind': kind,
        'total_points': len(all_points), 'covered_points': len(all_points) - len(missing_points), 'missing_points': missing_points,
        'formula_conflicts': conflicts,
        'total_formulas': len(all_formulas), 'covered_formulas': len(all_formulas) - len(missing_formulas),
        'missing_formulas': missing_formulas,
        'stars': star_list, 'missing_stars': missing_stars,
        'total_anchor_pages': len(key_pages), 'covered_anchor_pages': len(key_pages) - len(missing_anchors),
        'missing_anchor_pages': missing_anchors, 'source_doubts': audit_data.get('doubts', []),
    }


def review_pages(rows, entries, context, policy):
    """Evaluate recorded risk against the current visual review, never a cached decision."""
    pending, ambiguous = [], []
    images, partial, badges = [], [], []
    for i, r in sorted(rows.items()):
        if r['badge']:
            badges.append(i)
        if r['risk'] == 3:
            partial.append(i)
            continue
        if r['risk'] or r['pending']:
            entry = entries[i]
            state = entry.get('visual_check', {}).get('state')
            if r['pending'] and state not in ('resolved', 'partial'):
                pending.append(i)
            elif state == 'partial':
                partial.append(i)
            elif state != 'resolved':
                if r['risk'] == 2 and entry.get('level') != 'R3' and not entry.get('pending_local'):
                    if not policy.context_supported(context.get(str(i), ''), entry['text']):
                        if entry.get('text_only_formula'):
                            partial.append(i)
                        else:
                            ambiguous.append(i)
                else:
                    images.append(i)
    return dict(pending_local=pending, image_pages=images, badge_pages=badges,
                unresolved=partial, formula_context_pages=ambiguous,
                blocked=bool(pending or images or ambiguous))


def section_check(topics, points, prose):
    """Keep checklist hints separate from factual claims and card coverage."""
    sections = []
    body = _bigrams(prose)
    for row in topics:
        if (not sections or (row['explicit'] and row['title'] != sections[-1]['title']) or row['file'] != sections[-1]['file']
                or row['n'] - sections[-1]['first'] >= 8):
            sections.append(dict(file=row['file'], first=row['n'], title=row['title'],
                                 explicit=bool(row['explicit']), matched=False))
        part = sections[-1]
        part['last'] = row['n']
        title = re.sub(r'^(?:第[一二三四五六七八九十百零\d]+[章篇节讲]|chapter\s+\d+)', '',
                       row['title'], flags=re.I).strip()
        terms = _bigrams(title)
        if terms and len(terms & body) >= min(4, len(terms)):
            part['matched'] = True
    missing = [sec for sec in sections if sec['title'] and not sec['matched']]
    gaps = []
    for n, point in points:
        if point.startswith('习题数据：'):
            expected = set(point.split('：', 1)[1].split())
            if prose and len(expected & set(re.findall(r'\d+(?:\.\d+)?', prose))) < 2:
                gaps.append(dict(unit=n, point=point))
            continue
        label, _, detail = point.partition('｜')
        if detail and len(_bigrams(detail) & body) >= 6:
            continue
        terms = _bigrams(re.sub(r'^[^:： ]{1,12}[:：]', '', label))
        if prose and re.fullmatch(r'[\u3400-\u9fff]{3,4}', label) and label not in prose:
            gaps.append(dict(unit=n, point=point))
        elif prose and len(terms) >= 2 and len(terms & body) < min(4, (len(terms)+1)//2):
            gaps.append(dict(unit=n, point=point))
    return dict(checklist_count=len(points), missing_topics=gaps, section_count=len(sections), section_preview=sections[:12],
                missing_sections=[sec for sec in missing if sec['explicit']] if prose and len(sections) > 1 else [],
                possible_gaps=missing[:12] if prose else [])


def check_priorities(report, stars, body, cited):
    text = _norm_text(body)
    report['missing_stars'] = [s for s in stars or [] if _norm_text(s) not in text]
    report['missing_anchor_pages'] = sorted(set(report['badge_pages']) - cited)


def format_matches(expected, actual):
    if expected == '自动选择':
        return actual in ('Word 文档 (.docx)', 'Markdown 文件 (.md)', 'PDF 文档 (.pdf)', '仅在对话中展示')
    return expected == actual


def output_issue(prefs, body):
    studio = prefs.get('studio', {})
    if '来源标注' not in prefs['addons']:
        if re.search(r'(?im)(?:^\s*(?:#+\s*)?(?:来源列表|参考来源|逐页分析与来源|重复页来源)\s*$|'
                     r'(?:原文出处|出处|(?<![\w])来源|图源|来源单元)\s*[:：]|〔单元\s*\d+|'
                     r'(?<![a-z])p\.\s*\d+|第\s*\d+\s*页|[\[【（(]\s*单元\s*\d+)', body):
            return '未勾选来源标注，请移除成品中的出处，内部保留核验记录'
    if studio.get('images') == '仅文字解释' and re.search(r'!\[[^\]\n]*\]\s*[(\[]|<img\b|!\[\[', body, re.I):
        return '未勾选保留重要原图，请用文字解释并移除插图'
    return ''


def finish(report, plan, body, stars, output_format, omissions, invalid, prose, policy):
    prefs = plan['style']
    plan_id = report['plan_id']
    report['checks'].update(reading='complete', references='invalid' if invalid else
                            ('in_range' if _RE_CITED_PAGE.search(body) else 'absent'))
    if not body.strip():
        return dict(report, blocked=True, reason='仅检查进度，尚未验收正文')
    if not _norm_text(body) or not format_matches(prefs['format'], output_format):
        return dict(report, blocked=True, reason='须提供最终正文及与计划一致的实际输出格式')
    issues = policy.check_typesetting(body)
    if issues:
        return dict(report, blocked=True, reason=policy.FORMULA_GUIDE, formula_layout=issues)
    if report.get('formula_conflicts'):
        return dict(report, blocked=True, reason='成品与原文或知识卡的公式符号或上下标冲突，请核对原件并修正')
    if invalid:
        return dict(report, blocked=True, invalid_references=invalid, reason='引用越界、范围倒置或文件不唯一。多文件请用 [相对路径.pdf] p.1 或唯一单元号')
    issue = output_issue(prefs, body)
    if issue:
        return dict(report, blocked=True, reason=issue)
    if '来源标注' in prefs['addons'] and plan['document_pages'] and not _RE_CITED_PAGE.search(body):
        return dict(report, blocked=True, reason='已选来源标注，请在正文标出来源页、段或单元号')
    checks = report['checks']
    checks['fact_comparisons'] = report.get('fact_comparisons', 0)
    checks['fact_ambiguous'] = report.get('fact_ambiguous', 0)
    if report.get('fact_conflicts'):
        checks['facts'] = 'conflict'
        return dict(report, blocked=True, reason='正文与来源存在事实冲突，请按 fact_conflicts 的行号和来源核对。不能用遗漏说明豁免。')
    if checks['fact_comparisons']:
        checks['consistency'] = 'no_conflict_detected'
    if not _norm_text(prose):
        return dict(report, blocked=True, reason='请提供引用以外的正文')
    matched = report.get('source_overlap') if plan['mode'] == 'lite' else (
        bool(report.get('covered_points') or report.get('covered_formulas'))
        if report.get('total_points') or report.get('total_formulas') else None)
    if 'total_points' in report:
        report['checks']['coverage'] = {k: report[k] for k in (
            'covered_points', 'total_points', 'covered_formulas', 'total_formulas')}
    if matched is not None:
        report['checks']['relevance'] = 'overlap' if matched else 'no_overlap'
    if plan['mode'] == 'lite' and not report['source_overlap']:
        return dict(report, blocked=True, reason='正文与来源缺少可核对的共同术语或公式，请保留原文关键词、短引或核图记录中的依据')
    if stars is None and (report.get('badge_pages') or report.get('total_anchor_pages')):
        return dict(report, blocked=True, reason='请核实角标与标星清单并传 stars，确认无标星才传空列表')
    if report['missing_stars']:
        return dict(report, blocked=True, reason='补齐标星重点')
    if (report.get('total_points') or report.get('total_formulas')) and not (
            report.get('covered_points') or report.get('covered_formulas')):
        return dict(report, blocked=True, reason='正文未匹配任何知识卡要点或公式，请核对正文')
    if report.get('section_count'):
        checks['sections'] = dict(total=report['section_count'], flagged=len(report['missing_sections']),
                                  review_hints=report['possible_gaps'], topics=report['checklist_count'],
                                  topic_hints=report['missing_topics'][:12])
        if prefs['detail'] == '精炼摘要' or prefs['scope'] == '仅重点与例题':
            report['missing_sections'] = []
            report['missing_topics'] = []
    # Output selection never relaxes reading, review, conflicts or marked priorities.
    if prefs['detail'] == '精炼摘要' or prefs['scope'] == '仅重点与例题':
        omitted = {k: len(report.get(k, [])) for k in ('missing_points', 'missing_formulas')}
        if report.get('total_points') and omitted['missing_points'] == report['total_points']:
            return dict(report, blocked=True, reason='摘要未匹配任何知识卡要点，请核对正文')
        report['condensed'] = omitted
        for k in omitted:
            report.pop(k, None)
    if '来源标注' not in prefs['addons']:
        report.pop('missing_anchor_pages', None)
    warnings = [k for k in ('missing_points', 'missing_formulas', 'missing_anchor_pages', 'missing_sections', 'missing_topics', 'unresolved') if report.get(k)]
    required = {f'{k}:{i}': item for k in warnings for i, item in enumerate(report[k], 1)}
    missing = {k: v for k, v in required.items() if len((omissions or {}).get(k, '').strip()) < 8}
    if missing:
        return dict(report, blocked=True, reason='优先补齐漏项。误报、摘要取舍及未解项须逐项说明', exceptions_required=missing)
    # Avoid echoing saved prompts, source excerpts and empty audit arrays on success.
    return dict(complete=True, blocked=False, checks=report["checks"], plan_id=plan_id, mode=plan['mode'],
                review=warnings, exceptions=omissions or {}, condensed=report.get('condensed', {}),
                unresolved=report.get('unresolved', []))
