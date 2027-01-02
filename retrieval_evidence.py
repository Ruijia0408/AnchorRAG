"""Validate original references and annotate evidence after ranking."""
from contextlib import closing
from dataclasses import dataclass
from typing import Callable
import json
from pathlib import Path
import sqlite3

import anchor_qa
from dbcore import table_exists
from pages3 import compact
import policy
from retrieval_runtime import terms
import usage3


@dataclass(frozen=True)
class Scope:
    docs: Path
    root: Path
    folder: Path
    key: Callable[[Path], str]

    @classmethod
    def resolve(cls, docs, relative, key):
        root = docs.resolve()
        folder = (docs / relative).resolve()
        if not folder.is_relative_to(root):
            raise ValueError('超出资料库')
        return cls(docs, root, folder, key)

    def allows(self, path):
        return Path(path).is_relative_to(self.folder)


def card_rows(docs, cursor, relative: Path):
    predicate = 'card is not null and alias is null'
    sql = f'select uid,name,h,page,card,checked from unit where {predicate}'
    params = ()
    if relative.parts:
        # Upgrade existing libraries lazily. Keep reused cards and accept both path separators.
        path = r"replace(name, '\', '/') collate nocase"
        cursor.execute(f'create index if not exists ix_search_card_path on unit({path}) where {predicate}')
        name = relative.as_posix()
        if (docs / relative).is_file():
            sql += f' and {path} = ?'
            params = (name,)
        else:
            # '/' immediately precedes '0' in SQLite's sort order. Exclude sibling prefixes.
            sql += f' and {path} >= ? and {path} < ?'
            params = (name + '/', name + '0')
    return cursor.execute(sql + ' order by checked desc,rowid desc', params)



def load_cards(db, scope: Scope, read_rows):
    # Load reusable knowledge cards within scope
    cards = {}
    if table_exists(db, 'unit'):
        with closing(db.cursor()) as card_db:
            card_db.row_factory = sqlite3.Row
            for r in read_rows(card_db, scope.folder.relative_to(scope.root)):
                if r['uid'] in cards:
                    continue
                p = (scope.docs / r['name']).resolve()
                if not scope.allows(p) or not p.is_relative_to(scope.root) or not p.is_file() or scope.key(p) != r['h']:
                    continue
                card = json.loads(r['card'])
                text = ' '.join(card['points'] + card['formulas'] + card['links']) + ' ' + card['note']
                cards[r['uid']] = (text, r)
    return cards


def verified_hits(db, scope: Scope, rows, ranked, limit):
    """Reject stale references before counting a candidate against the hit limit."""
    hits = []
    for idx in ranked:
        if len(hits) >= limit:
            break
        k, body, _ = rows[idx]
        paths = []
        # A busy index may still list moved files. Count only verified references.
        with closing(db.execute(
            'select path,page,part,h from origin where id=? and in_scope(path) order by path,page',
            (k,),
        )) as candidates:
            for path, page, part, expected in candidates:
                p = Path(path)
                try:
                    if p.resolve().is_relative_to(scope.root) and p.is_file() and scope.key(p) == expected:
                        paths.append((str(p.relative_to(scope.docs)), page, part))
                        if len(paths) == 4:
                            break
                except OSError:
                    continue
        if not paths:
            continue
        p, page_no, part_no = paths[0]
        hits.append({
            'file': p,
            'page': page_no,
            'part': part_no,
            'text': body,
            'also': paths[1:],
            'same_text_sources': [{'file': path, 'page': page}
                                  for path, page, _ in paths[1:]],
        })
    return hits


def add_locations(result, locations):
    warnings = result['warnings']
    shown = {(h['file'], h['page']) for h in result['hits'] + result.get('structures', [])}
    extra = {}
    for loc in locations:
        ref = loc['file'], loc['page']
        if ref not in shown:
            extra.setdefault(ref, loc)
    if extra:
        result['other_phrase_locations'] = list(extra.values())
        result['phrase_hint'] = '另有相同片段，可能来自不同上下文。仅供定位，引用前请核实原页。'
    if len(result['hits']) > 1:
        differences = usage3.discrepancies(result['hits'], limit=3)
        if differences:
            result['possible_conflicts'] = differences
            warnings.append('平行表述中的数字或否定词有出入，可能是转录误差，请核对两份原件。')


def add_notes(result, q, cards):
    q_word_set = set(terms(q)) if cards else set()
    if cards and q_word_set:
        min_match = min(2, len(q_word_set))
        hit_compacts = [compact(hit['text']) for hit in result['hits']]
        scored = []
        for body, r in cards.values():
            overlap = len(q_word_set & set(terms(body)))
            if overlap >= min_match:
                scored.append((overlap, body, r))
        scored.sort(key=lambda x: x[0], reverse=True)
        result['knowledge'] = [
            {
                'file': r['name'],
                'page': r['page'],
                'verified': bool(r['checked']),
                'model_note': body[:420],
            }
            for _, body, r in scored[:2]
            if not any(compact(body).endswith(hc) for hc in hit_compacts)
        ]


def add_context(result, db, scope: Scope, q):
    if anchor_qa.CONTEXT_REQUEST.search(q):
        adjacent = anchor_qa.nearby(db, scope.docs, scope.folder, result['hits'], scope.key)
        if adjacent:
            result['context'] = adjacent
            result['context_note'] = '仅为首条命中的同文件邻页。核对章节与推导是否连续，按实际页码引用。'


def apply_policy(result, db, docs):
    warnings = result['warnings']
    review_pages = {}
    for section in ('hits', 'structures', 'knowledge', 'context'):
        for hit in result.get(section, []):
            dec = policy.lookup(db, docs / hit['file'], hit['page'])
            hit['basis'] = dec['basis']
            if section == 'structures':
                hit['note'] = dec['reason'] or dec['basis']
            if dec['action'] != 'text':
                hit['risk'] = dec['reason']
                hit['action'] = dec['action']
                review_pages[hit['file'],hit['page']] = dict(
                    file=hit['file'], page=hit['page'], action=dec['action'], reason=dec['reason'])
    if review_pages:
        result['review_pages'] = list(review_pages.values())
        warnings.append('仅对引用的风险页查原图。local 表示等待本地核验，急用时看原图。')
