import unittest
from unittest.mock import patch, Mock
import align_dml
import speech
import qalign
import audio_local
import numpy as np


class AlignTests(unittest.TestCase):
    def test_resume_both_grids(self):
        for span in [22000, 24000]:
            old = list(speech.gaps([], 180000, span))
            self.assertEqual(speech.resume_windows([], 180000, set(old[:3])), old)
        with self.assertRaises(ValueError):
            speech.resume_windows([], 180000, {(1, 2000)})

    def test_bounds(self):
        for length in [1000, 24001, 24949, 24950, 900000]:
            parts = list(speech.windows(0, length))
            self.assertEqual(parts[-1][1], length)
            self.assertTrue(all(0 < b-a <= 25000 for a,b in parts))
            for (_,end),(start,_) in zip(parts,parts[1:]):
                self.assertEqual(end-start, 900)

    def test_ffmpeg_clock(self):
        with patch.object(speech, 'run') as run:
            speech.pcm('file',1,60000,64000)
            args = run.call_args.args[0]
            self.assertEqual([args[i+1] for i,a in enumerate(args) if a=='-ss'],['58.0','2.0'])
            self.assertIn('aresample=16000:async=1:first_pts=0',args)

    def test_long_text(self):
        import hashlib
        for t in ['example','a'*421]:
            old = hashlib.sha256((qalign.VERSION+'\0'+t).encode()).hexdigest()
            self.assertEqual(audio_local.signature(t)==old, len(t)<=420)
        model = Mock()
        model.run.return_value = [np.array([[[1,0],[0,1]]])]
        with patch.object(qalign,'inputs',return_value=([('a',0,1)],{'input_ids':np.array([[151705,151705]])})):
            self.assertEqual(qalign.align(model,bytes(64000),'a'*421,0),[[0,1,0,80]])

    @patch('align_dml.write_json')
    @patch('qalign.align',return_value=[[0,1,0,80]])
    @patch('qalign.session')
    @patch('align_dml.choose',return_value=(0,'device'))
    def test_fallback(self,choose,session,cpu,report):
        engine = align_dml.Engine()
        engine.gpu = Mock(side_effect=RuntimeError('lost'))
        for _ in range(2):
            self.assertEqual(engine.align(bytes(64000),'a',0,8),cpu.return_value)
        engine.gpu.assert_called_once()
        session.assert_called_once()
        self.assertEqual(report.call_args.args[1]['provider'],'CPU')
        engine.close()

    @patch('align_dml.write_json')
    @patch('qalign.align',return_value=[])
    @patch('qalign.session')
    @patch('align_dml.choose',return_value=(0,'device'))
    def test_short_and_gpu(self,choose,session,cpu,report):
        engine = align_dml.Engine()
        engine.gpu=Mock(return_value=[[0,1,0,80]])
        engine.align(bytes(64000),'a',0,2)
        choose.assert_not_called()
        engine.align(bytes(64000),'a',0,9)
        self.assertEqual(report.call_args.args[1]['provider'],'DirectML')
        engine.close()

    def test_clipped_onset(self):
        model = Mock()
        def logits(*indices):
            return [np.eye(32)[[list(indices)]]]
        invalid = logits(1, 12, 3, 15)
        model.run.side_effect = [invalid, logits(6, 8, 9, 15), invalid, logits(1, 8, 9, 15)]
        args = ([('a',0,1),('b',2,3)], {'input_ids':np.full((1,4),151705)})
        with patch.object(qalign,'inputs',return_value=args):
            self.assertEqual(qalign.align(model,bytes(128000),'a b',5000),
                             [[0,1,5080,5240],[2,3,5320,5800]])
            self.assertEqual(qalign.align(model,bytes(128000),'a b',5000),[])
        self.assertEqual(model.run.call_count,4)
