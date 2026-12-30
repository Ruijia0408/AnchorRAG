"""Local planning rules for chapter depth and lightweight topic coverage."""
import re
from collections import Counter

_HEADING = re.compile(r'^(?:第[一二三四五六七八九十百零\d]+[章篇节讲]|chapter\s+\d+|#{1,4}\s+|\d+(?:\.\d+)+\.?\s+(?=[A-Za-z\u3400-\u9fff]))', re.I)
_DEEP = re.compile(r'推导|定理|证明|例题|习题|解题|适用条件|derivation|theorem|worked example|\bexercise\s*\d', re.I)
_GOAL = re.compile(r'全量|逐页|查漏|完整推导|系统复习|期末|跨文件|逐题|建档|comprehensive|exam prep', re.I)
_REVIEW = '先独立重读原件，再对照 saved。逐项找漏段、条件、例外、正负号、上下标、单位、图例坐标和题目数据；有差异提交完整修订卡，未解写 doubts。'


def heading(text):
    for line in text.splitlines()[:5]:
        title = line.strip()
        if len(title) <= 80 and _HEADING.match(title):
            return title
    return ''


def topic(text):
    title = heading(text)
    if title:
        return title
    for line in re.split(r'[\n。；]', text):
        if 6 <= len(line.strip()) and re.search(r'[\u3400-\u9fffA-Za-z]', line):
            return line.strip()[:70]
    return ''


def key_points(text):
    points = []
    lines = text.splitlines()
    for index, line in enumerate(lines):
        raw = line.strip()
        value = raw.lstrip('➢➤•◆▪❑✅✓★ ').strip()
        if re.match(r'^(?:exercise|习题|例题)\s*\d+', value, re.I):
            # The question's answers are usually below the prompt.
            numbers = list(dict.fromkeys(re.findall(r'(?<![\d.])\d{2,}(?:\.\d+)?(?=\s*(?:k?J|mg|mol|℃|%))', text)))
            points.append('习题数据：' + ' '.join(numbers[:16]) if len(numbers) >= 2 else value[:80])
        elif raw.startswith(('➢','➤','✓','❑','◆','▪')) and not re.match(r'^(?:定义|要点|适用条件|结论|注意|重点|例外)\s*[:：]', value):
            label = re.split(r'[:：\(（]', value)[0].strip()
            if not (3 <= len(label) <= 24) or re.search(r'[，。；]', label):
                continue
            if label != value:
                points.append(label)
                if len(points) >= 3:
                    break
                continue
            detail = next((x.strip() for x in lines[index+1:] if x.strip()), '')
            if detail.startswith(('❑','◆','▪')):
                detail = ''
            points.append(value + ('｜' + detail[:56] if detail else ''))
        if len(points) >= 3:
            break
        if points and points[-1].startswith('习题数据：') and re.match(r'^(?:exercise|习题|例题)', value, re.I):
            continue
        if re.match(r'^(?:定义|要点|适用条件|结论|例题|注意|重点|例外|definition|example|conclusion)\s*[\d一二三四五六七八九十]*[：:、. ]', value, re.I):
            points.append(value[:80])
            if len(points) == 3:
                break
    return points


def classify(text, cue, visual, formula):
    flags = set(cue.get('flags', ()))
    # A short title alone triggers pure_image in the visual detector.
    if (text.strip() and cue.get('img_cov', 0) < 0.1 and not cue.get('diag_curves')
            and 'pure_image' in flags):
        flags.remove('pure_image')
    if visual and (formula == 'R3' or flags & {'pure_image', 'pua_garble', 'vector_heavy', 'figure_heavy'}):
        return 'strict', '复杂图形、纯图、乱码或公式冲突'
    if formula or _DEEP.search(text) or cue.get('badges'):
        return 'balanced', '公式、推导、例题或重点'
    return 'lite', '常规正文'


def plan(lib, documents, media, first, last, goal, *, all_sections=False):
    import pages3
    force = bool(_GOAL.search(goal))
    all_strict = bool(re.search(r'严格全图|每页(?:都)?看原图|逐页核图|逐页看原图', goal))
    blocks = []
    offset = 0
    import page_reader
    for path in documents:
        size = lib.length(path)
        lo, hi = max(1, first-offset), min(size, last-offset)
        offset += size
        if hi < lo:
            continue
        visual = pages3.visual(path)
        parts = None if visual else pages3.split_text(path)
        window = page_reader.cue_window(path, lib.key(path), lo, hi) if visual else None
        with pages3.index_document(path) as doc:
            for pg in range(lo, hi+1):
                if doc is not None:
                    page = doc[pg-1]
                    text = page.get_text(sort=True)
                    cue = window.raw[pg]
                elif visual:
                    text, cue = '', {'flags': ['pure_image']}
                else:
                    text, cue = parts[pg-1], {}
                title = heading(text)
                if pg == lo or (title and title != blocks[-1]['title']) or len(blocks[-1]['pages']) >= 12:
                    blocks.append(dict(file=str(path.relative_to(lib.docs)), first=pg,
                                       title=title or path.stem, pages=[]))
                blocks[-1]['pages'].append(classify(text, cue, visual, lib.policy.formula_risk(text)))
    tiers, sections = [], []
    for block in blocks:
        labels = [x[0] for x in block['pages']]
        deep = force or 'balanced' in labels or labels.count('strict') * 2 >= len(labels)
        depth = ['strict' if all_strict or tag == 'strict' else 'balanced' if deep else 'lite'
                 for tag in labels]
        tiers.extend(depth)
        reasons = sorted({why for tag, why in block['pages'] if tag != 'lite'})
        if all_strict:
            reasons = ['任务目标要求逐页核图']
        sections.append(dict(file=block['file'], title=block['title'], first=block['first'],
                             last=block['first']+len(depth)-1, counts=dict(Counter(depth)),
                             reasons=reasons or ['任务目标要求全量' if force else '常规正文']))
    mode = ('strict' if all_strict or (tiers and set(tiers) == {'strict'}) else
            'balanced' if media or force or any(t != 'lite' for t in tiers) else 'lite')
    report = dict(counts=dict(Counter(tiers)), media_files=len(media),
                  sections=sections if all_sections else sections[:40], section_count=len(sections))
    if all_sections:
        report['page_risks'] = [pair for block in blocks for pair in block['pages']]
    return mode, tiers, report


def review_task(item, stage):
    if stage == 'review':
        item['verify'] = _REVIEW
    elif stage == 'analysis':
        item['extract'] = '记录原文定义、条件、推导、图表信息与例外，不确定之处写 doubts。'


def expand(cards):
    """One chapter and one shared explanation, with explicit per-page attribution."""
    out = []
    for card in cards:
        if not isinstance(card, dict) or 'parts' not in card:
            out.append(card)
            continue
        parts = card['parts']
        if (set(card) != {'chapter', 'note', 'parts'} or not isinstance(parts, list)
                or not 2 <= len(parts) <= 12 or not all(isinstance(card[k], str) and card[k].strip()
                                                        for k in ('chapter', 'note'))):
            raise ValueError('跨页卡需 chapter、note、2–12 个连续 parts')
        nums = [p.get('unit') if isinstance(p, dict) else None for p in parts]
        if any(type(n) is not int for n in nums) or nums != list(range(nums[0], nums[0]+len(nums))):
            raise ValueError('跨页卡单元须连续递增')
        for i, part in enumerate(parts):
            if part.get('portable') or 'chapter' in part:
                raise ValueError('跨页卡不可标独立复用或覆盖共同章节')
            label = f"单元{nums[0]}–{nums[-1]} · {card['chapter']}"
            note = part.get('note', '')
            if not isinstance(note, str):
                raise ValueError('单页笔记应为文本')
            out.append(dict(part, chapter=card['chapter'],
                            note='\n'.join(filter(None, [label, card['note'] if i == 0 else '', note]))))
    return out
