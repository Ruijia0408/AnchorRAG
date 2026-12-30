"""Atomic fact review for summaries, study cards and draft answers."""
from collections import Counter
import re
import unicodedata

import fact_check
from fact_model import Judge
from fact_retrieval import Index
import fact_sources
import summary_validation as validation

_SPLIT = re.compile(r'(?<=[。！？；;!?])|(?<!\d)\.(?=\s|$)|[，,]\s*(?:但是|但|而且|同时|并且|然而|and |but )', re.I)
_UNIVERSAL = re.compile(r'所有|全部|总是|一定|必然|任何|均能|无论|\b(always|all|every|never)\b', re.I)
_LIMIT = re.compile(r'仅当|只有|前提|如果|当.+时|在.+(?:下|时)|理想|限定|仅适用|\b(if|only|provided|assuming|ideal)\b', re.I)
_VISUAL = re.compile(r'图中|图示|画面|图表|曲线|颜色|柱状|表中|diagram|graph|chart|figure', re.I)
_EXTRA = re.compile(r'^(?:补充知识|课外补充|额外说明|external knowledge)\s*[:：]', re.I)
_CAUSE = re.compile(r'导致|引起|造成|使得|causes?|leads? to', re.I)


def atoms(body):
    for no, line in enumerate(body.splitlines(), 1):
        if re.match(r'^\s*(?:#{1,6}\s|[|:\s-]+$)', line):
            continue
        refs = tuple(validation._named_ranges(line))
        clean = validation._FACT_REF.sub('', validation._FILE.sub('', line))
        extra = bool(_EXTRA.match(clean.strip()))
        clean = _EXTRA.sub('', clean.strip())
        for part in _SPLIT.split(clean):
            part = re.sub(r'^\s*(?:[-*•]\s+|\d+[、.)]\s+)', '', part)
            claim = part.strip(' \t。；;.!?！？[]【】()（）*')
            if len(validation._norm_text(claim)) < 3:
                continue
            slots = [dict(relation=k[0], value=display) for k, _, display, _ in fact_check.patterns(claim)
                     if k[0] != 'negation' or display == '否定']
            cause = _CAUSE.split(claim, maxsplit=1)
            condition = re.match(r'((?:若|当|在|如果|只有|仅当)[^，,]{1,80})[，,]', claim)
            item = dict(line=no, claim=claim, slots=slots[:12], extra=extra)
            if len(cause)==2:
                item.update(cause=cause[0], effect=cause[1])
            if condition:
                item['condition'] = condition[1]
            yield item, refs


def _compact(s):
    return re.sub(r'[\s。；;.!！?？]+$', '', unicodedata.normalize('NFKC', s).strip())


def _label(claim, status, quote):
    # New precision unsupported by any number is insufficient, not a contradiction.
    if re.search(r'\d', claim) and not re.search(r'\d', quote) and status != 'insufficient':
        return 'insufficient'
    if (status != 'insufficient' and _UNIVERSAL.search(claim) and not _UNIVERSAL.search(quote)
            and _LIMIT.search(quote) and not _LIMIT.search(claim)):
        return 'missing_condition'
    return status


def _one(claim, sources, judge):
    raw = [s for s in sources if s.text and s.loc['basis'] not in ('card','frame','transcription','image')]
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
    if literal and literal.loc.get('warning'):
        return dict(status='unverified', method='flagged_transcript', source=literal.loc)
    if literal:
        return dict(status='supported', method='literal', source=literal.loc, quote=claim[:180])
    quantities = [(key, value) for key, value, _, _ in fact_check.patterns(claim) if key[0]=='quantity']
    if len(quantities)==1:
        for source in raw:
            if not source.loc.get('warning'):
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
    if source.get('warning'):
        return dict(status='unverified', method='flagged_transcript', source=source, quote=quote)
    return dict(status=_label(claim, status, quote), method='semantic', source=source, quote=quote)


def _picture(claim, candidate, judge):
    loc = candidate.loc
    fallback = dict(status='unverified', method='manual', source=loc,
                    tool='video_frame' if 'start_ms' in loc else 'original_image')
    if not judge.model:
        return fallback
    try:
        image = fact_sources.picture(loc)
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


def resolve(item, refs, index, judge):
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
        visual = _picture(claim, picture, judge)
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
        other = [s for s in global_hits if s.loc['file']==filename][:3]
        if not other:
            other = [s for s in primary if s.loc['file']==filename][:3]
        if not other:
            continue
        alternative = _one(claim, other, judge)
        view = next((s for s in other if s.visual), None)
        if view and alternative['status'] in ('insufficient', 'unverified'):
            alternative = _picture(claim, view, judge)
        if alternative['status'] in ('contradicted','supported','missing_condition'):
            if {alternative['status'], result['status']} == {'contradicted','supported'}:
                return dict(status='disputed', method='cross_file', evidence=[result, alternative])
            if not refs and result['status'] in ('insufficient','unverified'):
                result = alternative
            else:
                result.setdefault('other_sources', []).append(alternative)
    return result


def review(body, sources, snapshot, start=1, amount=6, mode='auto', *, all_batches=False):
    if start < 1 or not 1 <= amount <= 20 or mode not in ('auto','rules'):
        raise ValueError('start 从1开始，amount 为1至20，mode 为 auto 或 rules')
    claims = list(atoms(body))
    if not claims or start > len(claims):
        raise ValueError('没有可核验的断言或起点越界')
    index = Index(sources, enabled=mode=='auto')
    judge = Judge(snapshot, enabled=mode=='auto')
    items = []
    counts = Counter()
    end = start-1
    for pos in range(start-1, len(claims), amount):
        items = []
        for n, (item, refs) in enumerate(claims[pos:pos+amount], pos+1):
            decision = resolve(item, refs, index, judge)
            items.append(dict(id=n, **item, **decision))
            counts[decision['status']] += 1
            end = n
        if not all_batches or any(it['status'] not in ('supported', 'supplement') for it in items):
            break
    return dict(total=len(claims), next_start=end+1 if end<len(claims) else None,
                items=items, counts=dict(counts),
                review=[it['id'] for it in items if it['status'] not in ('supported','supplement')],
                model=judge.model[0] if judge.model else None, calls=judge.calls, cache_hits=judge.hits,
                retrieval='BM25+BGE+rerank' if index.used_dense else 'BM25',
                warnings=list(dict.fromkeys(index.warnings+judge.warnings)))


def verify_facts(plan_id: str, body: str, start: int = 1, amount: int = 6, mode: str = 'auto') -> dict:
    """总结、知识卡或问答逐条查证。用 summary_plan 的 plan_id 限定资料和页段；仅勾选来源标注时在正文按行注明来源，补充知识单独以“补充知识：”起行。
    auto 本地检索、语义与疑点原图核对；rules 仅规则。沿 next_start 继续，review 逐一回查。分批结果不替代 summary_check。"""
    return run_plan(plan_id, body, start, amount, mode)


def run_plan(plan_id, body, start=1, amount=6, mode='auto', *, all_batches=False):
    import summary_flow as flow
    plan = flow._load(plan_id)
    if flow._snapshot(plan['target'])[2] != plan['snapshot']:
        raise ValueError('资料变化，请重新规划')
    units = None if plan['mode']=='lite' else flow.lib.full_status(plan['job'])['total']
    _, invalid = flow._references(plan, body, units)
    if invalid:
        return dict(blocked=True, invalid_references=invalid)
    sources = list(fact_sources.collect(plan))
    result = review(body, sources, plan['snapshot'], start, amount, mode, all_batches=all_batches)
    if flow._snapshot(plan['target'])[2] != plan['snapshot']:
        raise ValueError('核对期间资料变化，请重新规划')
    return dict(plan_id=plan_id, blocked=bool(result['review'] or result['next_start']), **result)
