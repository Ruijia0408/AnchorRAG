"""Reproducible local page-location probes. All evidence stays under Background."""
from pathlib import Path
import json
import random
import re
import statistics
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import rag
from dbcore import BACKGROUND, DOCS, open_db, write_json


def generate(conn, count):
    rows = conn.execute("""select path,page,body from origin join vec using(id)
        where length(body)>35 union all
        select path,page,body from branch join vec using(id) join source_page using(uid)
        where length(body)>35 order by 1,2,3""").fetchall()
    random.Random(42).shuffle(rows)
    cases, seen, queries = [], set(), set()
    for path, page, body in rows:
        rel = Path(path).relative_to(DOCS)
        if len(rel.parts) < 2 or (path,page) in seen:
            continue
        words = re.findall(r'[一-鿿a-zA-Z0-9]{8,24}', body)
        if not words:
            continue
        phrase = max(words,key=len)[:16]
        if phrase in queries:
            continue
        queries.add(phrase)
        seen.add((path,page))
        cases.append(dict(scope=rel.parts[0],query=phrase,file=str(rel),page=page))
        if len(cases) == count:
            break
    return cases


def run(cases):
    results = []
    for case in cases:
        start = time.perf_counter()
        result = rag.search_index(case['query'], scope=case['scope'], refresh=False,
                                  batch_rank=True)
        hits = result['hits'] + result.get('structures', [])
        matched = any((h['file'],h['page']) == (case['file'],case['page']) for h in hits)
        same_text = any((s['file'],s['page']) == (case['file'],case['page'])
                        for h in hits for s in h.get('same_text_sources', []))
        literal = any((s['file'],s['page']) == (case['file'],case['page'])
                      for s in result.get('other_phrase_locations', []))
        results.append(dict(**case,found=matched,including_same_text=matched or same_text,
                            located=matched or same_text or literal,
                            seconds=round(time.perf_counter()-start,3),warnings=result['warnings']))
    if not results:
        raise ValueError('请先建立课程索引')
    timing = sorted(x['seconds'] for x in results)
    summary = dict(count=len(results),found=sum(x['found'] for x in results),
                   median=statistics.median(timing),p95=timing[(len(timing)*95-1)//100],
                   including_same_text=sum(x['including_same_text'] for x in results),
                   located=sum(x['located'] for x in results),
                   mode='reranked',
                   warnings=sum(bool(x['warnings']) for x in results))
    write_json(BACKGROUND / ('benchmark-' + summary['mode'] + '.json'), dict(summary=summary,results=results))
    print(summary,flush=True)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--generate', action='store_true')
    parser.add_argument('--limit', type=int, default=100)
    args = parser.parse_args()
    target = BACKGROUND / 'location-cases.json'
    if args.generate or not target.exists():
        with open_db(rag.DB_PATH,readonly=True) as db:
            write_json(target,generate(db,100))
    run(json.loads(target.read_bytes())[:args.limit])
