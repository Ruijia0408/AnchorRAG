"""Plan-local hybrid retrieval. A high retrieval score is never an entailment label."""
import re

from dbcore import MODELS
from fact_check import _includes


def terms(text):
    return re.findall(r'[a-z0-9]+|[\u3400-\u9fff]', text.lower()) + re.findall(r'(?=([\u3400-\u9fff]{2}))', text)


class Index:
    def __init__(self, sources, enabled=True, *, backend=None):
        self.backend = backend
        # Nonvisual notes are not original evidence and can crowd every raw page
        # out of the bounded candidate list. Visual notes may still locate a frame.
        self.sources = sources = [s for s in sources if s.loc['basis'] != 'card' or s.visual]
        self.warnings = []
        self.dense = enabled and (backend is not None or all((MODELS / f'{name}.{ext}').is_file()
                                     for name in ('rank', 'bge') for ext in ('json', 'onnx')))
        self.bm = None
        if any(s.text for s in sources):
            from rank_bm25 import BM25Plus
            self.bm = BM25Plus([terms(s.text) or [''] for s in sources], delta=0)
        self.used_dense = False

    def _hybrid(self, query, pool, scores):
        backend = self.backend
        if backend is None:
            import retrieval_runtime as backend
        with backend.session():
            vector = backend.query_vector(query)
            # Bound new embeddings on an unindexed collection. Prefer cited and lexical hits.
            dense = {i: float(vector @ backend.query_vector(self.sources[i].text)) for i in pool}
            top = sorted(pool, key=lambda i: dense[i]+scores[i]*0.18, reverse=True)[:6]
            ranking = backend.batch_scores(query, tuple(self.sources[i].text for i in top))
            return [i for _, i in sorted(zip(ranking, top), reverse=True)]

    def find(self, query, refs):
        scores = self.bm.get_scores(terms(query)).tolist() if self.bm else [0.] * len(self.sources)
        maximum = max(scores, default=0) or 1
        scores = [s/maximum for s in scores]
        order = sorted(range(len(scores)), key=scores.__getitem__, reverse=True)
        cited = [i for i in order if any(_includes(r, self.sources[i].loc) for r in refs)]
        pool = list(dict.fromkeys(cited[:6]+order[:16]))
        texts = [i for i in pool if self.sources[i].text and self.sources[i].loc['basis'] != 'card']
        if self.dense and len(texts)>1:
            try:
                top = self._hybrid(query, texts, scores)
                self.used_dense = True
                order = list(dict.fromkeys(top+order))
            except InterruptedError:
                raise
            except Exception as exc:
                self.dense = False
                self.warnings.append('向量检索或重排失败，改用词项检索：'+type(exc).__name__)
        if refs:
            allowed = set(cited)
            primary = [i for i in order if i in allowed]
        else:
            primary = order
        # Reserve one hit per additional file even when a document dominates the top ranks.
        pool = list(order[:16])
        seen = {self.sources[i].loc['file'] for i in pool}
        for i in order[16:]:
            name = self.sources[i].loc['file']
            if name not in seen:
                pool.append(i)
                seen.add(name)
                if len(pool) >= 20:
                    break
        return [self.sources[i] for i in primary[:8]], [self.sources[i] for i in pool]
