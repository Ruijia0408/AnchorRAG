"""Native and structural ranking; scoring functions are supplied by the caller."""
from dataclasses import dataclass
from functools import cached_property
from typing import Callable

import numpy as np

import anchor_qa
import phrase_rank
from retrieval_runtime import terms


@dataclass(frozen=True)
class Scorer:
    query_vector: Callable
    score: Callable
    batch_scores: Callable
    label: str = 'BGE-M3 + BM25 + BGE-reranker-v2-m3'


@dataclass(frozen=True)
class Query:
    text: str
    limit: int
    enhance: bool
    batch_rank: bool
    scorer: Scorer

    @cached_property
    def vector(self):
        return self.scorer.query_vector(self.text)


def _order(dense, lexical):
    scale = max(float(np.max(lexical)), 1e-8)
    return np.argsort(-(dense + 0.15 * lexical / scale))


def rank_origin(db, scope, query: Query, corpus, *, locations, result, mark):
    """Preserve distinct failure paths for subqueries and full questions."""
    rows, matrix, bm25 = corpus
    q, limit, scorer = query.text, query.limit, query.scorer
    enhance, batch_rank = query.enhance, query.batch_rank
    warnings = result['warnings']
    parts = anchor_qa.subqueries(q) if enhance and limit>=2 else []

    def rank_part(part):
        dense = matrix @ scorer.query_vector(part)
        lexical = bm25.get_scores(terms(part))
        order = _order(dense, lexical)
        pool = list(order[:max(8, limit)])
        literal = phrase_rank.literal_indices(part, rows)
        pool = phrase_rank.include(order, pool, literal)
        texts = tuple(rows[i][1] for i in pool)
        if batch_rank:
            scores = scorer.batch_scores(part, texts)
        else:
            scores = [scorer.score(part, text) for text in texts]
        ranked = sorted(pool, key=dict(zip(pool, scores)).get, reverse=True)
        return phrase_rank.prioritize(ranked, literal)

    if parts:
        try:
            groups = [rank_part(part) for part in parts]
            ranked = anchor_qa.interleave(groups)
            result['subqueries'] = parts
            result['ranking'] = scorer.label + ' (per question)'
        except Exception:
            warnings.append('分问检索不可用，已回退到完整问题。')
            parts = []
    if not parts:
        dense = matrix @ query.vector
        lex = bm25.get_scores(terms(q))
        order = _order(dense, lex)
        exact = phrase_rank.literal_indices(q, rows)
        locations.extend(phrase_rank.locations(db, rows, exact, 'origin', scope.docs, scope.key))
        candidates = phrase_rank.include(order, list(order[:max(12, limit * 2)]), exact)
        quantities = anchor_qa.quantities(q) if enhance and not exact else set()
        measured = set()
        if quantities:
            measured = {i for i, row in enumerate(rows) if quantities <= anchor_qa.quantities(row[1])}
            candidates = phrase_rank.include(order,candidates,measured)
        try:
            mark('recall')
            scores = None
            if batch_rank:
                try:
                    scores = scorer.batch_scores(q, tuple(rows[i][1] for i in candidates))
                except Exception as exc:
                    warnings.append(f'批量重排回退为逐条推理 {exc}')
            if scores is None:
                scores = [scorer.score(q, rows[i][1]) for i in candidates]
            ranked = sorted(candidates, key=dict(zip(candidates,scores)).get, reverse=True)
            if enhance and not exact:
                ranked = anchor_qa.balance_tail(q, ranked, dense, lex, limit)
            result['ranking'] = scorer.label
        except Exception as exc:
            warnings.append(f'重排序不可用 {exc}')
            ranked = candidates

        mark('rerank')
        ranked = phrase_rank.prioritize(ranked, exact or measured)
    if enhance:
        ranked = anchor_qa.distinct_pages(ranked,rows)
        ranked, trace = anchor_qa.select(q, ranked, rows, bm25, terms, limit)
        if trace:
            result['selection'] = trace
    return ranked


def search_structures(db, scope, query: Query, locations, result):
    import structure
    q, scorer = query.text, query.scorer
    warnings = result['warnings']
    rank_cache: dict[str, float] = {}

    def rerank(text: str) -> float:
        if text not in rank_cache:
            rank_cache[text] = scorer.score(q, text)
        return rank_cache[text]

    try:
        def prime(texts):
            try:
                rank_cache.update(zip(texts, scorer.batch_scores(q, tuple(texts))))
            except Exception as exc:
                warnings.append(f'结构重排回退为逐条推理 {exc}')
        paths = structure.search(
            db, q, query.limit, lambda: query.vector, terms, rerank, scope.allows,
            prime=prime if query.batch_rank else None, scope_key=str(scope.folder), locations=locations,
        )
        if paths:
            result['structures'] = paths
        stat = structure.stats(db)
        if stat['pending'] or stat['failed']:
            result['visual_progress'] = stat
    except Exception as exc:
        warnings.append(f'结构检索暂不可用 {str(exc)[:150]}')
