"""Atomic fact review for summaries, study cards and draft answers."""
from collections import Counter
import re
import unicodedata

import fact_check
from fact_model import Judge
from fact_retrieval import Index
import summary_validation as validation

_SPLIT = re.compile(r'(?<=[。！？；;!?])|\.(?=\s|$)|[，,]\s*(?:但是|但|而且|同时|并且|然而|and |but )', re.I)
_UNIVERSAL = re.compile(r'所有|全部|总是|一定|必然|任何|均能|无论|\b(always|all|every|never)\b', re.I)
_LIMIT = re.compile(r'仅当|只有|前提|如果|当.+时|在.+(?:下|时)|理想|限定|仅适用|\b(if|only|provided|assuming|ideal)\b', re.I)
_VISUAL = re.compile(r'图中|图示|画面|图表|曲线|颜色|柱状|表中|diagram|graph|chart|figure', re.I)
_EXTRA = re.compile(r'^(?:补充知识|课外补充|额外说明|external knowledge)\s*[:：]', re.I)
_CAUSE = re.compile(r'导致|引起|造成|使得|causes?|leads? to', re.I)


_ASSERTION = re.compile(
    r'[=<>≤≥≠%℃°]|[。！]|[+-]?\d+(?:\.\d+)?\s*[a-zA-Z]|是|为|有|不|无|能|会|可|必须|'
    r'属于|导致|引起|取决于|决定|等于|大于|小于|沸腾|结冰|成立|发生|存在|增加|减小|降低|升高|'
    r'产生|生成|合成|分解|影响|促进|抑制|包含|需要|支持|依赖|适用|溶于|[正负]相关|'
    r'\b(?:is|are|was|were|has|have|can|must|always|never|causes?|requires?)\b', re.I)


def atoms(body):
    lines = body.splitlines()
    for no, line, refs in validation.fact_lines(body):
        if re.fullmatch(r'[|:\s-]+', line):
            continue
        if ('|' in line and no < len(lines) and re.fullmatch(r'[|:\s-]+', lines[no])
                and '|' in lines[no] and not _ASSERTION.search(line)):
            continue
        clean, heading = re.subn(r'^\s*#{1,6}\s+', '', line)
        clean = clean.replace('**', '')
        clean = re.sub(r'^\s*(?:[-*•]\s+|\d+[、.)]\s+)', '', clean).strip()
        if heading and not (_ASSERTION.search(clean) or any(fact_check.patterns(clean))):
            continue
        for part in _SPLIT.split(clean):
            part = re.sub(r'^\s*(?:[-*•]\s+|\d+[、.)]\s+)', '', part)
            part, extra = _EXTRA.subn('', part.strip())
            claim = re.sub(r'(?:（\s*）|\(\s*\)|\[\s*\])\s*$', '', part).strip(' \t。；;.!?！？*|')
            norm = validation._norm_text(claim)
            if not norm or (len(norm) < 3 and not _ASSERTION.search(claim)):
                continue
            slots = [dict(relation=k[0], value=display) for k, _, display, _ in fact_check.patterns(claim)
                     if k[0] != 'negation' or display == '否定']
            cause = _CAUSE.split(claim, maxsplit=1)
            condition = re.match(r'((?:若|当|在|如果|只有|仅当)[^，,]{1,80})[，,]', claim)
            item = dict(line=no, claim=claim, slots=slots[:12], extra=bool(extra))
            if len(cause)==2:
                item.update(cause=cause[0], effect=cause[1])
            if condition:
                item['condition'] = condition[1]
            yield item, refs


def _compact(s):
    return re.sub(r'[\s。；;.!！?？]+$', '', unicodedata.normalize('NFC', s).strip())


def _label(claim, status, quote):
    # New precision unsupported by any number is insufficient, not a contradiction.
    if re.search(r'\d', claim) and not re.search(r'\d', quote) and status != 'insufficient':
        return 'insufficient'
    if status == 'supported' and not set(fact_check.quantities(claim)).issubset(fact_check.quantities(quote)):
        return 'insufficient'
    if (status != 'insufficient' and _UNIVERSAL.search(claim) and not _UNIVERSAL.search(quote)
            and _LIMIT.search(quote) and not _LIMIT.search(claim)):
        return 'missing_condition'
    return status


def _one(claim, sources, judge):
    candidates = [s for s in sources if s.text and s.loc['basis'] not in ('card','frame','transcription','image')]
    raw = [s for s in candidates if not s.loc.get('warning')]
    if candidates and not raw:
        return dict(status='unverified', method='flagged_transcript', source=candidates[0].loc)
    rule = fact_check.Audit([(1, claim, ())])
    literal = None
    for s in raw:
        rule.add(s.text, s.loc)
        if any(_compact(line)==_compact(claim) for line in re.split(r'[。；;\n]|(?<!\d)\.\s+', s.text)):
            literal = s
    checks = rule.result()
    if checks['fact_conflicts']:
        issue = checks['fact_conflicts'][0]
        return dict(status='contradicted', method='rule', source=issue['source'], quote=issue['evidence'], difference=issue['kind'])
    if checks['fact_ambiguous']:
        return dict(status='disputed', method='rule', sources=[s.loc for s in raw[:4]])
    if literal:
        return dict(status='supported', method='literal', source=literal.loc, quote=claim[:180])
    quantities = [(key, value) for key, value, _, _ in fact_check.patterns(claim) if key[0]=='quantity']
    if len(quantities)==1:
        for source in raw:
            for key, value, _, sentence in fact_check.patterns(source.text):
                if (key, value) == quantities[0]:
                    return dict(status='supported', method='equivalent_quantity', source=source.loc, quote=sentence[:180])
    if not raw:
        return dict(status='insufficient', method='retrieval')
    candidates = raw[:4]
    texts = [s.text for s in candidates]
    if len(candidates) == 1:
        parts = [p.strip() for p in re.split(r'(?<=[。！？；])|\n+', texts[0]) if p.strip()]
        if 1 < len(parts) <= 4:
            texts = parts
            candidates = candidates * len(parts)
    result = judge.decide(claim, texts)
    if not result:
        return dict(status='unverified', method='fallback', source=raw[0].loc)
    status, i, quote = result
    if not i:
        return dict(status='insufficient', method='semantic', source=raw[0].loc)
    source = candidates[i-1].loc
    return dict(status=_label(claim, status, quote), method='semantic', source=source, quote=quote)


def _picture(claim, candidate, judge, read_picture=None):
    loc = candidate.loc
    fallback = dict(status='unverified', method='manual', source=loc,
                    tool='video_frame' if 'start_ms' in loc else 'original_image')
    if not judge.model:
        return fallback
    try:
        if read_picture is None:
            from fact_sources import picture as read_picture
        image = read_picture(loc)
        result = judge.decide(claim, [], image=image)
    except InterruptedError:
        raise
    except (IndexError, ValueError, OSError, KeyError, RuntimeError) as exc:
        judge.warnings.append('原图读取失败：'+type(exc).__name__)
        return fallback
    if not result:
        return fallback
    status, _, quote = result
    return dict(status=_label(claim, status, quote), method='frame' if 'start_ms' in loc else 'page_image',
                source=loc, quote=quote)


def resolve(item, refs, index, judge, read_picture=None):
    claim = item['claim']
    if item['extra']:
        return dict(status='supplement', method='declared')
    if len(claim)>900:
        return dict(status='unverified', method='split_required')
    primary, global_hits = index.find(claim, refs)
    if not primary:
        return dict(status='insufficient', method='citation')
    first = primary[0].loc['file']
    selected = [s for s in primary if s.loc['file']==first]
    result = _one(claim, selected, judge)
    picture = next((s for s in selected if s.visual), None)
    if picture and (any(s.loc['basis']=='asr' for s in selected) or result['status']!='supported' or _VISUAL.search(claim) or picture.loc['basis']=='frame'):
        visual = _picture(claim, picture, judge, read_picture)
        if {visual['status'], result['status']} == {'supported', 'contradicted'}:
            result = dict(status='disputed', method='multimodal', evidence=[result, visual])
        elif visual['status'] in ('supported','contradicted','missing_condition') or result['status']=='insufficient':
            result = visual
        else:
            result['visual_review'] = visual
    if result['status'] in ('insufficient', 'unverified') and refs:
        nearby = [s for s in global_hits if s not in primary and s.loc['file']==first][:2]
        if nearby:
            result['related'] = [s.loc for s in nearby]
    # Evaluate the strongest additional documents separately: do not let
    # matching text in one book silently validate a citation to another.
    files = list(dict.fromkeys(s.loc['file'] for s in primary+global_hits if s.loc['file'] != first))
    for filename in files[:2]:
        other = [s for s in primary if s.loc['file']==filename][:3]
        if not other:
            other = [s for s in global_hits if s.loc['file']==filename][:3]
        if not other:
            continue
        alternative = _one(claim, other, judge)
        view = next((s for s in other if s.visual), None)
        if view and alternative['status'] in ('insufficient', 'unverified'):
            alternative = _picture(claim, view, judge, read_picture)
        if alternative['status'] in ('contradicted','supported','missing_condition'):
            if {alternative['status'], result['status']} == {'contradicted','supported'}:
                return dict(status='disputed', method='cross_file', evidence=[result, alternative])
            if not refs and result['status'] in ('insufficient','unverified'):
                result = alternative
            else:
                result.setdefault('other_sources', []).append(alternative)
    return result


def review(body, sources, snapshot, start=1, amount=6, mode='auto', *, all_batches=False,
           read_picture=None, index_factory=None, judge_factory=None):
    if read_picture is None:
        from fact_sources import picture as read_picture
    if start < 1 or not 1 <= amount <= 20 or mode not in ('auto','rules'):
        raise ValueError('start 从1开始，amount 为1至20，mode 为 auto 或 rules')
    claims = list(atoms(body))
    if not claims or start > len(claims):
        raise ValueError('没有可核验的断言或起点越界')
    index = (index_factory or Index)(sources, enabled=mode=='auto')
    judge = (judge_factory or Judge)(snapshot, enabled=mode=='auto')
    items = []
    counts = Counter()
    end = start-1
    for pos in range(start-1, len(claims), amount):
        items = []
        for n, (item, refs) in enumerate(claims[pos:pos+amount], pos+1):
            decision = resolve(item, refs, index, judge, read_picture)
            items.append(dict(id=n, **item, **decision))
            counts[decision['status']] += 1
            end = n
        if not all_batches or any(it['status'] not in ('supported', 'supplement') for it in items):
            break
    coverage = dict(total=len(claims), processed=sum(counts.values()), supported=counts['supported'],
                    supplements=counts['supplement'], pending=len(claims)-end,
                    needs_review=sum(counts.values())-counts['supported']-counts['supplement'],
                    start=start, end=end)
    return dict(total=len(claims), coverage=coverage, next_start=end+1 if end<len(claims) else None,
                items=items, counts=dict(counts),
                review=[it['id'] for it in items if it['status'] not in ('supported','supplement')],
                model=judge.model[0] if judge.model else None, calls=judge.calls, cache_hits=judge.hits,
                retrieval='BM25+BGE+rerank' if index.used_dense else 'BM25',
                warnings=list(dict.fromkeys(index.warnings+judge.warnings)))


def verify_facts(plan_id: str, body: str, start: int = 1, amount: int = 6, mode: str = 'auto') -> dict:
    """总结、知识卡或问答逐条查证。用 summary_plan 的 plan_id 限定资料和页段；仅勾选来源标注时在正文按行注明来源，补充知识单独以“补充知识：”起行。
    每条课外断言单独标记。auto 本地检索、语义与疑点原图核对，rules 仅规则。沿 next_start 继续，review 逐一回查。coverage 仅统计本次处理的已提取断言，pending 为后续数量。分批结果不替代 summary_check。"""
    return run_plan(plan_id, body, start, amount, mode)


def run_plan(plan_id, body, start=1, amount=6, mode='auto', *, all_batches=False):
    from fact_plan import verify
    import fact_sources
    import summary_store
    return verify(plan_id, body, start, amount, mode, all_batches=all_batches,
                  plans=summary_store, evidence=fact_sources, reviewer=review)
