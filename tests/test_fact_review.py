"""Synthetic review checks, including isolation, cache invalidation and fallback."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class Review(unittest.TestCase):
    def setUp(self):
        import fact_review as r
        from fact_sources import Evidence
        self.r = r
        self.source = lambda text, name='a.txt', n=1: Evidence(text, dict(file=name, page=n, unit=n, basis='page_text'))

    def test_atomic(self):
        items = list(self.r.atoms('温度升高使反应加快，但催化剂不会改变平衡常数。 p.1\n补充知识：来自课外。'))
        self.assertEqual(len(items), 3)
        self.assertTrue(items[2][0]['extra'])
        self.assertEqual(items[0][1][0][2], 1)
        self.assertEqual(list(self.r.atoms('光照不足导致植株生长缓慢。'))[0][0]['cause'], '光照不足')

    def test_scope_and_conflicts(self):
        docs = [self.source('样品质量为10 mg。'), self.source('样品质量为20 mg。', 'b.txt')]
        result = self.r.review('样品质量为10 mg [a.txt] p.1', docs, [], mode='rules')
        self.assertEqual(result['items'][0]['status'], 'disputed')
        self.assertEqual(result['items'][0]['method'], 'cross_file')
        self.assertEqual(self.r.review('样品质量为10 mg [c.txt] p.1', docs, [], mode='rules')['review'], [1])

    def test_unavailable(self):
        x = self.r.review('加热能加快反应。', [self.source('温度升高能提高反应速率。')], [], mode='rules')
        self.assertEqual(x['items'][0]['status'], 'unverified')
        self.assertEqual(x['calls'], 0)

    def test_cache_and_untrusted_output(self):
        import fact_model as m
        answer = dict(index=1, status='supported', quote='原文')
        with tempfile.TemporaryDirectory() as d, patch.object(m,'CACHE',Path(d)), \
                patch.object(m,'identity',return_value=['test']), patch.object(m,'_infer',return_value=answer) as infer:
            j = m.Judge(['a'])
            for _ in range(2):
                self.assertTrue(j.decide('陈述', ['原文']))
            self.assertEqual(j.hits, 1)
            m.Judge(['b']).decide('陈述', ['原文'])
            j.decide('陈述', ['原文变化'])
            self.assertEqual(infer.call_count, 3)
            self.assertIsNone(j.decide('陈述', ['找不到引文']))
            self.assertIsNone(j.decide('陈述', ['找不到引文']))
            self.assertEqual(infer.call_count, 5)

    def test_pagination(self):
        src = self.source('声速取决于介质。温度影响声速。')
        result = self.r.review(src.text, [src], [], amount=1, mode='rules')
        self.assertEqual(result['next_start'], 2)
        self.assertEqual(result['counts'], {'supported':1})

    def test_constraints(self):
        self.assertEqual(self.r._label('所有气体均满足该方程','contradicted','理想气体满足该方程'), 'missing_condition')
        self.assertEqual(self.r._label('每升高10度必然翻倍','contradicted','升温加快速率'), 'insufficient')

    def test_frame_disagrees(self):
        from fact_sources import _media
        from fact_model import Judge
        rows=[(0,1000,'asr','样品质量为10 mg。','', '', ''),(500,500,'frame','样品质量为20 mg。','', '', '')]
        docs=list(_media(rows,'a.mp4',1))
        with patch.object(Judge,'decide',return_value=('contradicted',1,'20 mg')), \
                patch('fact_model.identity',return_value=['test']), patch('fact_sources.picture',return_value=b'frame'):
            x=self.r.review('样品质量为10 mg',docs,[])
            self.assertEqual(x['items'][0]['status'],'disputed')
            self.assertEqual(x['items'][0]['evidence'][1]['source']['start_ms'],500)

    def test_space_normalization_keeps_numbers(self):
        import fact_model as m
        with tempfile.TemporaryDirectory() as d, patch.object(m,'CACHE',Path(d)), patch.object(m,'identity',return_value=['test']):
            j=m.Judge(['doc'])
            with patch.object(m,'_infer',return_value=dict(index=1, status='contradicted', quote='建立于 1271 年')):
                self.assertEqual(j.decide('年份不同',['建立于1271年'])[2], '建立于1271年')
                self.assertIsNone(j.decide('年份不同',['建立于1272年']))

    def test_full_reuses_one_index_and_stops_on_issue(self):
        from fact_retrieval import Index
        docs=[self.source('样品质量为10 mg。实验完成。')]
        with patch('fact_review.Index', wraps=Index) as build:
            report=self.r.review('实验完成。样品质量为0.01 g。样品质量为30 mg。实验完成。',docs,[],amount=1,mode='rules',all_batches=True)
            self.assertEqual(build.call_count,1)
            self.assertEqual(report['review'],[3])
            self.assertEqual(report['counts']['supported'],2)
            self.assertEqual(report['next_start'],4)
