import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


@unittest.skipUnless(sys.platform == 'win32', 'Windows local runtime')
class AdaptiveTests(unittest.TestCase):
    def test_low_vram_and_missing_counters(self):
        import idle_index as idle
        with patch('align_dml.adapters', return_value=[(0,'small',1024**3)]) as cards, patch('psutil.virtual_memory') as ram:
            ram.return_value.available = 6*1024**3
            self.assertEqual(idle.idle_resources(101,0,2048),(0,6144))
            self.assertEqual(idle.idle_resources(65,100,2048),(65,6144))
            ram.return_value.available = 1024**3
            self.assertEqual(idle.idle_resources(0,100,2048),(0,1024))
            cards.return_value.append((1,'discrete',8*1024**3))
            self.assertEqual(idle.idle_resources(5,100,2048),(5,100))
            cards.return_value = []
            self.assertEqual(idle.idle_resources(101,0,2048),(101,0))

    def test_two_processes(self):
        import asr_policy as policy
        script = """import asr_policy as p
p.on_battery=lambda:False
s=p.GpuSlot()
print(int(s.acquire()))"""
        with tempfile.TemporaryDirectory() as tmp, patch.object(policy,'BACKGROUND',Path(tmp)/'Background'), patch.object(policy,'on_battery',return_value=False):
            policy.BACKGROUND.mkdir()
            def probe():
                return subprocess.check_output([sys.executable,'-X','utf8','-c',script],
                    cwd=Path(policy.__file__).parent,timeout=10,
                    env=dict(os.environ,ANCHORRAG_DATA=tmp)).strip()
            slot=policy.GpuSlot()
            try:
                self.assertTrue(slot.acquire())
                self.assertTrue(slot.acquire())
                self.assertEqual(probe(),b'0')
            finally:
                slot.release()
            self.assertEqual(probe(),b'1')
            self.assertTrue(slot.acquire())
            slot.release()

    def test_on_battery(self):
        import asr_policy
        with patch.object(asr_policy,'on_battery',return_value=True):
            self.assertFalse(asr_policy.GpuSlot().acquire())

    def test_shared_slot(self):
        import speech, align_dml, localvision, asr_policy
        with patch.object(asr_policy,'on_battery',return_value=False):
            with localvision.Batch('4B') as batch:
                self.assertTrue(batch.slot.acquire())
                w=speech.Worker()
                w.provider='vulkan'
                with self.assertRaises(RuntimeError):
                    w._run(b'')
                engine=align_dml.Engine()
                with self.assertRaises(RuntimeError):
                    engine.gpu(b'', 'test', 0)
            self.assertTrue(engine.slot.acquire())
            engine.close()
            self.assertTrue(w.slot.acquire())
            w._cpu('test')
            self.assertTrue(batch.slot.acquire())
            batch.reset_server()

    def test_dml_cpu_fallback(self):
        import align_dml
        with patch.object(align_dml,'choose',return_value=(0,'test')), patch('asr_policy.on_battery',return_value=False), patch('qalign.session'), patch('qalign.align',return_value=[[0,1,0,80]]), patch.object(align_dml,'write_json'):
            engine=align_dml.Engine()
            engine.slot.acquire=Mock(return_value=False)
            self.assertEqual(engine.align(bytes(64000),'a',0,8),[[0,1,0,80]])
            self.assertIsNone(engine.device)
            engine.close()

    def test_busy_gpu_low_memory(self):
        import localvision as vision
        with tempfile.TemporaryDirectory() as tmp, patch.object(vision,'big',Path(tmp)), patch.object(vision,'vision_device',return_value=('Vulkan0','card',12000,11000)), patch('psutil.virtual_memory') as ram:
            for name in ('Qwen3.5-9B-Q4_K_M.gguf','mmproj-F16.gguf'):
                (Path(tmp)/name).touch()
            ram.return_value.available=512*2**20
            with vision.Batch('9B') as batch:
                batch.slot.acquire=Mock(return_value=False)
                batch.spawn=Mock()
                self.assertIsNone(batch.qwen(None))
                batch.spawn.assert_not_called()
                self.assertIn('内存不足',batch.errors[0])
                self.assertIsNone(batch.port)
