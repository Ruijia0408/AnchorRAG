"""Isolated retrieval evaluation. See benchmarks/README.md for usage and metrics."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import random
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
CMRC_SHA = 'e9ff74231f05c230c6fa88b84441ee334d97234cbb610991cd94b82db00c7f1f'


def sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf8')


def lock_suite():
    """One heavy run at a time per Windows temp directory. The OS releases the lock on exit."""
    global _lock
    if os.name == 'nt':
        import msvcrt
        handle = (Path(tempfile.gettempdir()) / 'anchorrag-evaluation.lock').open('a+b')
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            handle.close()
            raise RuntimeError('Evaluation directory is busy') from None
        _lock = handle


def isolated(name):
    import psutil
    if 'dbcore' in sys.modules or (ROOT / 'Documents').exists() or (ROOT / '.git').exists():
        raise RuntimeError('Use an exported source snapshot without live data')
    base = Path(os.environ['ANCHORRAG_BENCH']).resolve(strict=True)
    if base.is_relative_to(ROOT) or not base.is_dir():
        raise ValueError('Choose a separate output directory')
    if any((p / '.git').exists() or (p / 'Documents').is_dir() and (p / 'knowledge.sqlite').exists()
           for p in (base,*base.parents)):
        raise ValueError('Refusing output inside a repository or active knowledge base')
    models = Path(os.environ['ANCHORRAG_MODELS']).resolve(strict=True)
    lock_suite()
    out = Path(tempfile.mkdtemp(prefix=name + '-', dir=base))
    os.environ.update(ANCHORRAG_DATA=str(out / 'data'), ANCHORRAG_MODELS=str(models),
                      OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1', TOKENIZERS_PARALLELISM='false')
    for key in ('LOCALRAG_4B_DIR', 'LOCALRAG_9B_DIR', 'LOCALRAG_ASR_PYTHON'):
        os.environ.pop(key, None)
    sys.path.insert(0, str(ROOT))
    proc = psutil.Process()
    if sys.platform == 'win32':
        proc.nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
        proc.cpu_affinity(proc.cpu_affinity()[-6:])
    import dbcore
    if dbcore.DATA != out / 'data' or dbcore.DOCS != out / 'data/Documents':
        raise RuntimeError('Isolation check failed')
    save(dbcore.BACKGROUND / 'asr.json', {'threads': 3, 'model': '0.6B'})
    print(out, flush=True)
    return out, dbcore


def budget():
    import psutil
    from asr_policy import cpu_temperature
    ceiling = 83
    for _ in range(90):
        temp = cpu_temperature()
        if temp and temp >= ceiling:
            ceiling = 79
        elif psutil.virtual_memory().available >= 4 * 1024**3 and psutil.cpu_percent(interval=None) < 80:
            return
        time.sleep(2)
    raise RuntimeError('Resource guard stopped evaluation. Completed rows remain on disk.')


def case(uid, group, query, gold, answers=(), split='dev'):
    return dict(id=uid, group=group, query=query, gold=gold, answers=list(answers), split=split)


def cmrc(folder, path):
    if sha(path) != CMRC_SHA:
        raise ValueError('CMRC 2018 dev file differs from pinned edition')
    rng = random.Random(20261227)
    entries = json.loads(path.read_bytes())['data']
    rng.shuffle(entries)
    cases = []
    for i, entry in enumerate(entries[:200]):
        para, = entry['paragraphs']
        text = para['context']
        file = f'{i:03}.txt'
        (folder / file).write_text(text, encoding='utf8')
        if i < 100:
            q = rng.choice(para['qas'])
            answers = sorted({a['text'] for a in q['answers'] if a['text'] and a['text'] in text})
            if not answers:
                raise ValueError(q['id'])
            cases.append(case(q['id'], 'cmrc', q['question'], [file + '#1'], answers,
                              'holdout' if i % 5 == 0 else 'dev'))
    return cases


def metrics(gold, ranked):
    if not gold:
        return {'empty': int(not ranked)}
    relevant = set(gold)
    if len(relevant) != len(gold):
        raise ValueError('Duplicate reference')
    seen = set()
    ranks = []
    for r, key in enumerate(ranked[:5], 1):
        if key in relevant and key not in seen:
            ranks.append(r)
            seen.add(key)
    def dcg(rr):
        return sum(1 / math.log2(i+1) for i in rr)
    return dict(hit1=int(1 in ranks), hit3=int(any(i <= 3 for i in ranks)), hit5=int(bool(ranks)),
                recall5=len(ranks)/len(relevant), complete5=int(seen == relevant),
                mrr5=1/ranks[0] if ranks else 0, ndcg5=dcg(ranks)/dcg(range(1, min(5, len(gold))+1)))


def main():
    import psutil
    ap = argparse.ArgumentParser()
    ap.add_argument('suite', choices=['cmrc','course'])
    ap.add_argument('--cmrc', type=Path)
    ap.add_argument('--batch', action='store_true')
    ap.add_argument('--focus',choices=['pairs','evidence','contrast'])
    args = ap.parse_args()
    if args.focus and args.suite!='course':
        ap.error('Focused probes require the course suite')
    out, db = isolated(args.suite)
    scope = 'Eval'
    folder = db.DOCS / scope
    folder.mkdir()
    if args.suite == 'cmrc':
        cases = cmrc(folder, args.cmrc)
    else:
        from course import generate
        cases = generate(folder)
    if len({c['id'] for c in cases}) != len(cases):
        raise ValueError('Duplicate case')
    random.Random(417).shuffle(cases)
    if args.focus=='pairs':
        cases=[c for c in cases if c['group']=='cross' or
               (c['group']=='application' and int(c['id'].split('-')[1])%10==0)]
    elif args.focus=='evidence':
        cases=[c for c in cases if not c['gold'] or
               (c['group']!='cross' and int(c['id'].split('-')[1])%10==0)]
    elif args.focus=='contrast':
        from course import contrast
        cases=contrast(folder, cases)
    save(out / 'cases.json', cases)
    import rag
    from asr_policy import cpu_threads
    models = {p: sha(db.MODELS / p) for p in ('rank.onnx','bge.onnx','rank.json','bge.json')}
    meta = dict(suite=args.suite,focus=args.focus, version=db.APP_VERSION, threads=cpu_threads(), models=models,
                batch=args.batch, python=sys.version.split()[0], ort=rag.ort.__version__,
                files=len(list(folder.iterdir())), cases=sha(out / 'cases.json'),
                sources={p.name: sha(p) for p in ROOT.glob('*.py')})
    save(out / 'meta.json', meta)
    budget()
    start = time.perf_counter()
    with db.open_db() as conn:
        meta['index_warnings'] = rag.sync(conn)
        meta['chunks'] = conn.execute('select count(*) from origin').fetchone()[0]
        meta['indexed'] = conn.execute('select count(*) from stamp').fetchone()[0]
    meta['index_seconds'] = time.perf_counter() - start
    save(out / 'meta.json', meta)
    print('indexed',meta['indexed'],meta['chunks'],round(meta['index_seconds'],2),flush=True)
    proc = psutil.Process()
    with (out / 'rows.jsonl').open('x', encoding='utf8') as log:
        for i, c in enumerate(cases):
            budget()
            start = time.perf_counter()
            try:
                result = rag.search(c['query'], scope=scope, check_image=False, batch_rank=args.batch)
            except Exception as exc:
                result = {'hits': [], 'warnings': [type(exc).__name__], 'error': True}
            elapsed = time.perf_counter() - start
            hits = result['hits'][:5]
            refs = [Path(h['file']).name+'#'+str(h['page']) for h in hits]
            measures = metrics(c['gold'], refs)
            if c['answers']:
                measures['answer5'] = int(any(k in c['gold'] and any(a in h['text'] for a in c['answers'])
                                              for k,h in zip(refs,hits)))
            row = dict(**c, ranked=refs, scores=measures, seconds=elapsed, rss=proc.memory_info().rss,
                       peak=getattr(proc.memory_info(),'peak_wset',None), error=result.get('error',False),
                       parts=result.get('subqueries',[]), evidence=result.get('evidence',{}),
                       ranking=result.get('ranking'), warnings=result.get('warnings',[]),
                       valid=sum((db.DOCS/h['file']).is_file() and bool(h.get('source_id')) for h in hits))
            log.write(json.dumps(row, ensure_ascii=False)+'\n')
            log.flush()
            if not i or i % 10 == 9:
                print(i+1, round(elapsed,3),len(refs),flush=True)
    save(out / 'complete.json', {'rows':len(cases),'sha':sha(out/'rows.jsonl')})


if __name__ == '__main__':
    main()
