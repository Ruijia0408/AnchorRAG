import hashlib
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


@unittest.skipUnless(sys.platform == 'win32', 'Windows scheduling')
class Devices(unittest.TestCase):
    def test_external_load(self):
        import idle_index as idle
        with patch('psutil.cpu_count', return_value=8), patch('asr_vulkan.windows_load', return_value=(11, 9000)) as gpu:
            self.assertEqual(idle.external_load(50, 88, {1: 0}, {1: 2}, 1, 30), (25, 11))
            gpu.assert_called_once_with({'pid_1'})
            gpu.side_effect = ValueError()
            self.assertEqual(idle.external_load(50, 88, {}, {1: 2}, 1, 30), (50, 88))
        self.assertTrue(idle.decision(idle.DEFAULT, True, 500, 10, 11, 100))

    def test_pause(self):
        import idle_index as idle
        with patch.object(idle, 'FLAG') as flag:
            flag.exists.return_value = True
            with self.assertRaises(InterruptedError):
                idle.Guard().between_pages()

    def test_alignment(self):
        import qalign
        with patch('asr_policy.cpu_threads', return_value=4) as base, patch('asr_policy.physical_cores', return_value=16), patch('psutil.Process') as proc:
            proc.return_value.cpu_affinity.return_value = list(range(32))
            self.assertEqual(qalign.alignment_threads(None), 8)
            self.assertEqual(qalign.alignment_threads(0), 4)
            base.return_value = 2
            self.assertEqual(qalign.alignment_threads(None), 2)

    def test_frames(self):
        import video3 as v
        from PIL import Image
        from contextlib import closing
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(':memory:')) as db:
            db.executescript("""create table video_event(job,t,frame);
                create table video_pick(job,t);
                create table video_job(id,state,issue);
                create table video_fact(frame,version,body,flag);""")
            frames = []
            for i in range(3):
                p = Path(tmp)/'img.png'
                Image.new('RGB', (2000, 20), (i,0,0)).save(p)
                f = hashlib.sha256(p.read_bytes()).hexdigest()
                p.rename(Path(tmp)/f)
                frames.append(f)
                db.execute('insert into video_event values(?,?,?)',(v.key('a'),i,f))
                db.execute('insert into video_pick values(?,?)',(v.key('a'),i))
            model = Mock()
            model.qwen.return_value = '有效的画面内容'
            with patch.object(v,'image_path',lambda h: Path(tmp)/h), patch.object(v,'status',return_value={'risks':0}):
                for _ in range(2):
                    v.recognize(db,None,'a',0,Mock(),Mock(),model)
            self.assertEqual(model.qwen.call_count,3)
            self.assertEqual([r[0] for r in db.execute('select frame from video_fact')],frames)
            self.assertIsNone(v._prepare_frame(Path(tmp)/frames[0],frames[1]))

    def test_gpu_counters(self):
        import asr_vulkan
        pdh = Mock()
        pdh.GetFormattedCounterArray.side_effect = [
            {'pid_1_luid_0_eng_0':70,'pid_2_luid_0_eng_0':21,'pid_3_luid_0_eng_0':13},
            {'adapter': 1024*2**20}]
        with patch.dict(sys.modules,win32pdh=pdh), patch.object(asr_vulkan,'dedicated_mb',return_value=8192), patch('time.sleep'):
            self.assertEqual(asr_vulkan.windows_load({'pid_1'}), (34,7168))
        pdh.CloseQuery.assert_called_once()
