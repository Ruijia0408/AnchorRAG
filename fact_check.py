"""Conservative sentence comparisons on supplied evidence, without model or file access."""
from collections import defaultdict
from decimal import Decimal
import re
import unicodedata


_LAYOUT = str.maketrans({**{n: chr(n-0xfee0) for n in range(0xff01, 0xff5f)},
                         '℃': '°C', 'º': '°', '−': '-', 'µ': 'μ'})
_UNITS = {}
for dimension, scales in {
    'mass': {3:'kg 千克', 0:'g 克', -3:'mg 毫克', -6:'μg 微克'},
    'length': {3:'km 千米', 0:'m 米', -2:'cm 厘米', -3:'mm 毫米'},
    'volume': {0:'L 升', -3:'mL ml 毫升', -6:'μL 微升'},
    'time': {0:'s 秒', -3:'ms 毫秒'},
    'pressure': {0:'Pa', 3:'kPa', 6:'MPa'},
    'voltage': {0:'V', -3:'mV'},
    'number': {-2:'%'},
    'celsius': {0:'°C'},
    'kelvin': {0:'K'},
}.items():
    for power, aliases in scales.items():
        for unit in aliases.split():
            _UNITS[unit] = (dimension, power)

_SUFFIX = '|'.join(sorted(_UNITS, key=len, reverse=True))
_NUMBER = re.compile(
    rf'(?<![a-zA-Z0-9_.])([+-]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][+-]?\d{{1,3}})?)'
    rf'(?:\s*({_SUFFIX})(?![a-zA-Z]))?')
_GROUPS = {
    'direction': ('增大 增加 升高 上升 提高 增长 加快 增强 增多 变大 变高 increase increases increased rise rises',
                  '减小 减少 降低 下降 减慢 减弱 变小 变低 decrease decreases decreased fall falls'),
    'comparison': ('大于 高于 超过 多于', '小于 低于 少于'),
    'condition': ('必要条件 necessary', '充分条件 sufficient'),
    'correlation': ('正相关 正比', '负相关 反比'),
    'height': ('越高', '越低'),
    'magnitude': ('越大', '越小'),
    'strength': ('越强', '越弱'),
    'effect': ('促进', '抑制'),
}
_WORDS = {word: (kind, side) for kind, groups in _GROUPS.items()
          for side, group in enumerate(groups) for word in group.split()}
_PREDICATE = re.compile('|'.join(
    r'\b' + word + r'\b' if word.isascii() else word
    for word in sorted(_WORDS, key=len, reverse=True)), re.I)
_NEG = re.compile(r'并不|并非|没有|不能|不会|不可|无法|不(?!仅|但|论|管|过|同|变|等式|足)|'
                  r'\b(?:does not|do not|did not|not|never|cannot)\b', re.I)
_POSITIVE = {'不能':'能', '不会':'会', '不可':'可', '没有':'有', '无法':'能', 'cannot':'can'}
_VERB = re.compile(r'能|会|可以|是|有|溶于|支持|允许|需要|属于|成立|存在|影响|具有|适用|符合|含|导电|导热|溶解|透光|'
                   r'\b(?:is|are|can|cannot|has|have|depends?|requires?|contains?|supports?)\b', re.I)
_SPLIT = re.compile(r'[。；;!?！？\n]|\.(?!\d)')
_SPACE = re.compile(r'[\s，,：:、*“”"（）()\[\]【】]+')
_SKIP = re.compile(r'错误示例|错误说法|误区|反例|错例|误写|纠错|并不是.+而是|而非|rather than', re.I)


def _slot(sentence, match, kind, value):
    # Retain the rest of the sentence, including conditions and other quantities.
    key = _SPACE.sub('', sentence[:match.start()] + '|' + sentence[match.end():])
    if len(re.findall(r'[a-zA-Z\u3400-\u9fff]', key)) >= 2:
        yield (kind, key), value, match[0], sentence


_TEMP = re.compile(r'(?<![A-Za-z0-9])([A-Z][a-z]?(?:\d*[A-Z][a-z]?)*\d*)\s*(熔点|沸点)?\s*(?:为|是|约为)?\s*[(]?\s*([+-]?\d+(?:\.\d+)?)\s*°C')
_TREND = re.compile(r'^([\u3400-\u9fff]{2,12})越([高低大小强弱])[,，]([^,，。]{2,22})越([高低大小强弱])(?:[,，]|$)')


def _properties(s):
    # A shared label in a comparison applies to both entries. Do not infer it
    # from a different line or a sentence with multiple property labels.
    compact = re.sub(r'\s+', '', s.replace('ºC', '°C'))
    label = re.match(r'^(熔点|沸点):', compact)
    for match in _TEMP.finditer(compact):
        symbol, kind, number = match.groups()
        kind = kind or (label[1] if label else '')
        if kind and (label or match.start() == 0 or compact[match.start()-1] in ',，'):
            yield ('temperature', kind+symbol), Decimal(number), number+'°C', s
    trend = _TREND.match(compact)
    if trend:
        x, direction, y, result = trend.groups()
        y = re.sub(r'^与(.+)间的', r'\1', y)
        y = re.sub(r'([异同]号)电荷', r'\1离子', y)
        group = next(k for k in ('高低','大小','强弱') if result in k)
        yield ('trend', (x, direction, y, group)), result, '越'+result, s


def _quantity(raw, unit):
    dim, scale = _UNITS.get(unit, ('number', 0))
    value = Decimal(raw).scaleb(scale)
    if dim == 'celsius':
        return 'kelvin', value + Decimal('273.15')
    return dim, value


def quantities(text):
    """Also handle short quotes such as '10 mg' with no grammatical subject."""
    for raw, unit in _NUMBER.findall(text.translate(_LAYOUT)):
        if len(raw) <= 24:
            yield _quantity(raw, unit)


# Each rule yields ((kind, subject), value, display, sentence) for both sides.
SENTENCE_RULES = (_properties,)


def patterns(text):
    # Keep superscripts, subscripts and case-sensitive symbols distinct.
    text = unicodedata.normalize('NFC', text or '').translate(_LAYOUT).replace('**', '')
    for sentence in _SPLIT.split(text):
        s = re.sub(r'^\s*(?:[-*#•]+\s*|\d+[、)]\s+)', '', sentence).strip()
        if not s or len(s) > 500 or _SKIP.search(s) or '$' in s:
            continue
        for rule in SENTENCE_RULES:
            yield from rule(s)
        # Compare a quantified subject even when the neighbouring explanation changes.
        # Retain conditional clauses to avoid conflating different circumstances.
        if not re.search(r'如果|若|除非|条件下|时[，,]|当|只有|假设|并非|不是', s):
            for clause in re.split(r'[，,]', s):
                prop = re.fullmatch(r'([\u3400-\u9fffA-Za-z]{2,16}(?:绝大多数|大多数|通常|一般|多数))'
                                    r'(不)?(导电|导热|溶解|透光|发光|稳定|反应)', clause.strip())
                if prop:
                    yield ('negation', 'property:' + prop[1] + prop[3]), int(bool(prop[2])), prop[0], s
        for match in _NUMBER.finditer(s):
            raw, unit = match.groups()
            if len(raw) > 24 or (not unit and not re.search(r'为|等于|是|达|约|[=:：]|\b(?:is|was|of)\b', s, re.I)):
                continue
            yield from _slot(s, match, 'quantity', _quantity(raw, unit))
        for match in _PREDICATE.finditer(s):
            kind, side = _WORDS[match[0].lower()]
            yield from _slot(s, match, kind, side)
        if _VERB.search(s) or _PREDICATE.search(s):
            clean, count = _NEG.subn(lambda m: _POSITIVE.get(m[0].lower(), ''), s)
            clean = re.sub(r'\b(depends|requires|contains|supports|increases|decreases)\b',
                           lambda m: m[1][:-1], clean, flags=re.I)
            key = _SPACE.sub('', clean)
            if count <= 1 and len(key) >= 4:
                yield ('negation', key), count, '否定' if count else '肯定', s


def _includes(ref, location):
    name, unit, first, last, _ = ref
    path = location['file'].replace('\\', '/').casefold()
    position = location['unit'] if unit else (location.get('page') or 0)
    return (first <= position <= last and
            (not name or ('/' + path).endswith('/' + name.replace('\\', '/').casefold())))


class Audit:
    """Stream evidence. Two distinct values make the comparison inconclusive."""

    def __init__(self, lines):
        self.claims = defaultdict(list)
        self.scopes = set()
        for line, prose, refs in lines:
            for key, value, display, sentence in patterns(prose):
                self.scopes.add(refs)
                self.claims[key].append((line, refs, value, display, sentence, {}))

    def accepts(self, location):
        return () in self.scopes or any(_includes(ref, location) for refs in self.scopes for ref in refs)

    def add(self, text, location):
        for key, value, display, sentence in patterns(text):
            for _, refs, actual, _, _, values in self.claims.get(key, ()):
                if len(values) >= 2 or (refs and not any(_includes(ref, location) for ref in refs)):
                    continue
                # A missing unit may be supplied by a table heading or context.
                if key[0] == 'quantity' and (value[0] == 'number') != (actual[0] == 'number'):
                    continue
                values.setdefault(value, (display, sentence, location))

    def result(self):
        conflicts, compared, ambiguous = [], 0, 0
        for (kind, _), items in self.claims.items():
            for line, _, actual, display, claim, values in items:
                if not values:
                    continue
                if len(values) > 1:
                    ambiguous += 1
                    continue
                compared += 1
                if actual in values or len(conflicts) >= 20:
                    continue
                expected, evidence, location = next(iter(values.values()))
                issue = kind
                if kind == 'quantity' and _NUMBER.fullmatch(expected)[2] != _NUMBER.fullmatch(display)[2]:
                    issue = 'unit'
                conflicts.append(dict(kind=issue, line=line, source=location,
                                      expected=expected, actual=display,
                                      evidence=evidence[:160], claim=claim[:160]))
        return dict(fact_conflicts=conflicts, fact_comparisons=compared, fact_ambiguous=ambiguous)
