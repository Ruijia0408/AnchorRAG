import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import auto_tune as tune


class Calibration(unittest.TestCase):
    def test_efficiency_and_bounds(self):
        self.assertEqual(tune.candidates(1), [1])
        self.assertEqual(tune.candidates(8), [2,4,8])
        rows=[dict(threads=n,latency=t) for n,t in [(2,.3),(4,.105),(8,.1)]]
        self.assertEqual(tune.select(rows)['threads'],4)
        with patch.object(tune.policy,'on_battery',return_value=False) as battery, patch.object(tune,'result',return_value={'threads':4}):
            self.assertEqual(tune.threads('rank',8),4)
            self.assertEqual(tune.threads('rank',2),2)
            battery.return_value=True
            self.assertEqual(tune.threads('rank',2),2)

    def test_startup_and_gain(self):
        results={'align':dict(latency=.3,startup=1),
                 'dml':dict(latency=.15,startup=4,adapter='card')}
        with patch.object(tune,'result',side_effect=results.get):
            self.assertFalse(tune.prefer_gpu((0,'card'),4))
            self.assertTrue(tune.prefer_gpu((0,'card'),32))
            results['dml']['latency']=.29
            self.assertFalse(tune.prefer_gpu((0,'card'),900))
            self.assertTrue(tune.prefer_gpu((0,'other'),900))

    def test_local_cache(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(tune,'BACKGROUND',Path(tmp)), patch.object(tune,'signature',return_value='sample') as sig:
            p=tune.path('rank')
            row=dict(key='sample',time=tune.time.time(),latency=.1,startup=1,threads=4)
            tune.write_json(p,row)
            self.assertEqual(tune.result('rank'),row)
            sig.return_value='changed'
            self.assertEqual(tune.result('rank'),{})
            sig.return_value='sample'
            for bad in [dict(time=0),dict(time='bad'),dict(threads=99),dict(latency=-1)]:
                tune.write_json(p,{**row,**bad})
                self.assertEqual(tune.result('rank'),{})
            p.write_bytes(b'incomplete')
            self.assertEqual(tune.result('rank'),{})

    def test_more_work_reconsidered(self):
        import align_dml
        with patch.object(align_dml,'choose',return_value=(0,'card')), patch.object(tune,'prefer_gpu',side_effect=[False,True]) as decide, patch('qalign.session'), patch('qalign.align',return_value=[]), patch.object(align_dml,'write_json'):
            e=align_dml.Engine()
            e.gpu=Mock(return_value=[[0,1,0,80]])
            for n in (5,5,35):
                e.align(bytes(64000),'a',0,n)
            self.assertEqual(decide.call_count,2)
            e.gpu.assert_called_once()
            e.close()

    def test_skip_busy(self):
        with patch.object(tune.policy,'on_battery',return_value=True), patch.object(tune.subprocess,'Popen') as spawn:
            tune.idle_step(Mock(),'py',Mock())
            spawn.assert_not_called()

    @unittest.skipUnless(tune.os.name=='nt','Windows worker')
    def test_cancel(self):
        with patch.object(tune.policy,'on_battery',return_value=False), patch.object(tune,'signature',return_value='key'), patch.object(tune,'result',return_value={}), patch.object(tune,'_retry',{}), patch.object(tune.psutil,'virtual_memory',return_value=Mock(total=16*tune.GIB,available=9*tune.GIB)), patch.object(tune.subprocess,'Popen') as spawn:
            proc=spawn.return_value.__enter__.return_value
            proc.poll.return_value=None
            tune.idle_step(Mock(side_effect=[None,InterruptedError()]),'py',Mock())
            proc.kill.assert_called_once()

    def test_reuse_profiles_without_subprocess(self):
        with patch.object(tune.policy,'on_battery',return_value=False), patch.object(tune,'signature',return_value='key'), patch.object(tune,'result',return_value={'threads':2}), patch.object(tune.psutil,'virtual_memory',return_value=Mock(total=16*tune.GIB,available=9*tune.GIB)), patch.object(tune.subprocess,'Popen') as spawn:
            tune.idle_step(Mock(),'py',Mock())
            spawn.assert_not_called()
