"""No model or daily data required for benchmark regression tests."""
from collections import Counter
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parents[1] / 'benchmarks'
sys.path.insert(0, str(HERE))
try:
    import run
    import course
    from media import cleaned, distance
    from report import GROUPS, details, latency, load_run
    from vision import norm
finally:
    sys.path.remove(str(HERE))


class Evaluation(unittest.TestCase):
    def test_multiple_sources(self):
        m = run.metrics(['A','B'], ['x','B','B','y','A'])
        self.assertEqual((m['hit1'],m['hit3'],m['recall5'],m['complete5']), (0,1,1,1))
        self.assertEqual(m['mrr5'], .5)
        self.assertAlmostEqual(m['ndcg5'], .62405052, places=6)
        m = run.metrics(['A','B'], ['A']*5+['B'])
        self.assertEqual((m['hit5'],m['complete5'],m['recall5']), (1,0,.5))
        with self.assertRaises(ValueError):
            run.metrics(['A','A'], ['A'])

    def test_no_evidence(self):
        self.assertEqual(run.metrics([], []), dict(empty=1))
        self.assertEqual(run.metrics([], ['A']), dict(empty=0))
        self.assertEqual(run.metrics(['A'], [] )['ndcg5'], 0)

    def test_transcription(self):
        self.assertEqual(distance(cleaned('测验，Ａ１２。'), '测验a12'), 0)
        self.assertEqual(distance('ABCD','AXCDE'),2)
        self.assertEqual(distance('', '两个'),2)
        self.assertEqual(norm('x^2 − y'), 'x²-y')
        self.assertNotEqual(norm('X'), norm('x'))

    def test_statistics(self):
        self.assertEqual(latency([dict(seconds=i, peak=2**20) for i in range(1,21)]),[10.5,19,1])

    def test_guard(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            (root/'Documents').mkdir()
            with patch.object(run,'ROOT',root), self.assertRaises(RuntimeError):
                run.isolated('probe')
            self.assertEqual(list((root/'Documents').iterdir()),[])

    def test_corruption(self):
        with TemporaryDirectory() as temp:
            folder=Path(temp)
            rows=folder/'rows.jsonl'
            rows.write_text((json.dumps(dict(group='cmrc'))+'\n')*100,encoding='utf8')
            run.save(folder/'complete.json',dict(rows=100,sha='wrong'))
            with self.assertRaisesRegex(ValueError,'altered'):
                load_run(folder,'cmrc')

    def test_output_escape(self):
        row=dict(group='tts',file='a',split='dev',errors=1,chars=2,hypothesis='<script>')
        self.assertNotIn('<script>',details([row]))

    @unittest.skipUnless(os.name=='nt','Windows font fixtures')
    def test_course(self):
        with TemporaryDirectory() as temp:
            folder=Path(temp)
            cases=course.generate(folder)
            self.assertEqual(Counter(x['group'] for x in cases),GROUPS['course'])
            self.assertEqual(len({x['id'] for x in cases}),400)
            self.assertEqual(len(list(folder.iterdir())),80)
            self.assertEqual(sum(x['split']=='holdout' for x in cases),80)
            groups={}
            for item in cases:
                for key in item['gold']:
                    self.assertTrue((folder/key.split('#')[0]).is_file())
                    self.assertEqual(groups.setdefault(key,item['split']),item['split'])
            self.assertEqual(len(groups),100)
