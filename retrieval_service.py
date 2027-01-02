"""Search orchestration, scoped refresh and query timing, independent of the MCP server."""
from dataclasses import dataclass
from typing import Callable
from pathlib import Path
import time

import anchor_qa
import catalog
from dbcore import open_db, table_exists
import index_state
import retrieval_evidence as evidence
from retrieval_ranking import Query, Scorer, rank_origin, search_structures


@dataclass(frozen=True)
class SearchIndex:
    docs: Path
    db_path: Path
    files: Callable
    key: Callable
    sync: Callable
    read_cards: Callable
    corpus: Callable


def _refresh(db, index: SearchIndex, scope: evidence.Scope, sources, refresh, mark):
    folder = scope.folder
    if all(table_exists(db, t) for t in ('branch', 'origin', 'source_page', 'vec')) and not table_exists(db, 'corpus_generation'):
        index_state.install(db)
    scoped = folder if refresh is None and folder != scope.root else None
    if refresh is None:
        refresh = index_state.changed(db, sources, scope.key, folder=scoped)
    try:
        warnings = index.sync(db, folder=scoped) if refresh else (
            [r[0] for r in db.execute("select warn from stamp where warn<>''")]
            if table_exists(db, 'stamp') else [])
    except InterruptedError:
        warnings = ['索引正在更新，仅返回当前可核对的已索引内容。']
        if not table_exists(db, 'origin'):
            return {'warnings': warnings, 'hits': []}, False

    if not table_exists(db, 'origin'):
        return {'warnings': warnings + ['索引尚未生成。'], 'hits': []}, False
    mark('refresh')
    db.create_function('in_scope', 1, scope.allows)
    folder_prefix = str(folder) + '\\'
    folder_space = str(folder) + ' '
    docs_prefix = str(scope.docs)
    warnings = [
        w for w in warnings
        if not w.startswith(docs_prefix) or w.startswith(folder_prefix) or w.startswith(folder_space)
    ]
    return {'warnings': warnings, 'hits': []}, True


def search_index(index: SearchIndex, scorer: Scorer, query, limit, refresh, scope, *,
                 text_only, enhance, batch_rank, timings):
    last = started = time.perf_counter()

    def mark(stage):
        nonlocal last
        if timings is not None:
            now = time.perf_counter()
            timings[stage] = now - last
            last = now

    area = evidence.Scope.resolve(index.docs, scope, index.key)
    sources = None
    if area.folder == area.root:
        sources = index.files()
        catalog.boundaries(scope, sources)
    elif refresh is None:
        sources = index.files(area.folder)

    with open_db(index.db_path, timeout=120) as db:
        result, ready = _refresh(db, index, area, sources, refresh, mark)
        if not ready or not query.strip():
            return result
        request = Query(query.strip()[:500], max(1, min(limit, 15)), enhance, batch_rank, scorer)
        cards = {} if text_only else evidence.load_cards(db, area, index.read_cards)
        corpus = index.corpus(
            db, 'origin', str(area.folder),
            'select id,body,v from vec where exists(select 1 from origin where origin.id=vec.id and in_scope(path))',
        )
        mark('load')
        locations = []
        rows = corpus[0]
        if rows:
            ranked = rank_origin(db, area, request, corpus, locations=locations, result=result, mark=mark)
            result['hits'] = evidence.verified_hits(db, area, rows, ranked, request.limit)

        mark('references')
        if not text_only and table_exists(db, 'branch'):
            search_structures(db, area, request, locations, result)

        mark('structure')
        evidence.add_locations(result, locations)
        evidence.add_notes(result, request.text, cards)
        if enhance and not text_only:
            evidence.add_context(result, db, area, request.text)
        evidence.apply_policy(result, db, area.docs)
        response = anchor_qa.prepare(request.text, result) if enhance else result
        mark('policy')
        if timings is not None:
            timings['total'] = last - started
        return response
