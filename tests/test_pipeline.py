import unittest
from unittest.mock import Mock, patch

import speech
import asr_vulkan
import localvision


class Pipeline(unittest.TestCase):
    def test_interruption_keeps_only_committed_audio_segments(self):
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(':memory:')) as c, patch.object(speech, 'Worker') as worker:
            c.executescript("""
                create table media_info(path,h,mtime,bytes,body);
                create table media_slot(path,state);
                insert into media_info values('clip','h',1,1,'{}');
                insert into media_slot values('clip','running');
            """)
            def interrupted(db, *args):
                db.execute("insert into speech_part(job,a,b,src) values('j',0,1,'audio')")
                db.commit()
                db.execute("insert into speech_part(job,a,b,src) values('j',1,2,'audio')")
                raise InterruptedError
            with patch.object(speech, 'process', side_effect=interrupted):
                with self.assertRaises(InterruptedError):
                    speech.transcribe_batch(c)
            worker.return_value.close.assert_called_once()
            self.assertEqual(c.execute('select a from speech_part').fetchall(), [(0,)])
            self.assertEqual(c.execute('select state from media_slot').fetchone()[0], 'paused')
            with patch.object(speech, 'process', return_value='') as resume:
                speech.transcribe_batch(c)
            resume.assert_called_once()


    def test_pcm_budget_and_identity(self):
        c = speech.AudioWindow(6)
        c.remember(('a', 0, 0, 1), b'123')
        c.remember(('b', 0, 0, 1), b'456')
        c.remember(('c', 0, 0, 1), b'789')
        self.assertIsNone(c.take(('a', 0, 0, 1)))
        self.assertIsNone(c.take(('c', 1, 0, 1)))
        self.assertEqual(c.take(('b', 0, 0, 1)), b'456')
        self.assertEqual(c.size, 3)

    @patch('speech.pcm', side_effect=lambda p,i,a,b: bytes([a]))
    def test_pipeline_order(self, decode):
        gate = Mock()
        gen = speech.audio_chunks('clip', 1, [(0,2),(2,4),(4,6)], {(2,4)},
                                  Mock(provider='vulkan'), gate, Mock())
        self.assertEqual(list(gen), [(0,2,bytes([0])), (4,6,bytes([4]))])
        self.assertEqual(decode.call_count, 2)
        self.assertEqual([c.args[1] for c in gate.call_args_list], [1,3])

    @patch('speech.pcm')
    def test_pause_before_decode(self, decode):
        gate = Mock(side_effect=InterruptedError)
        with self.assertRaises(InterruptedError):
            list(speech.audio_chunks('clip', 1, [(0,1)], set(), Mock(provider='cpu'), gate, Mock()))
        decode.assert_not_called()

    def test_vision_selection(self):
        raw = b'Vulkan0: AMD Radeon(TM) 610M (16222 MiB, 15411 MiB free)\nVulkan1: NVIDIA RTX (11944 MiB, 7000 MiB free)'
        with patch.object(localvision.subprocess,'check_output',return_value=raw):
            card = localvision.vision_device()
        self.assertEqual(localvision.placement('9B',card), ('Vulkan1','23'))
        self.assertEqual(localvision.placement('4B',card), ('Vulkan1','99'))
        self.assertEqual(localvision.placement('4B',None), ('none','0'))
        self.assertEqual(localvision.placement('9B',card,True), ('none','0'))

    def test_startup_failure_retry(self):
        batch = localvision.Batch('4B')
        batch.device = 'Vulkan1'
        batch._ensure_server = Mock(side_effect=[RuntimeError(), None])
        batch.request = Mock(return_value={'choices':[{'message':{'content':'ok'}}]})
        self.assertEqual(batch.qwen(None), 'ok')
        self.assertTrue(batch.cpu)
        self.assertEqual(batch._ensure_server.call_count, 2)

    @patch('asr_policy.report')
    @patch('asr_policy.Guard.wait')
    def test_one_bad_chunk_does_not_disable_gpu(self, *_):
        w = speech.Worker()
        w.trial = False
        w.provider = 'vulkan'
        w.device = {'description':'test'}
        w._available = Mock(return_value=True)
        data = dict(result=['ok','ok','',[]],elapsed=.1)
        w._run = Mock(side_effect=[asr_vulkan.ReviewNeeded(),data])
        with patch.object(speech.Worker,'_run',return_value=data) as cpu:
            self.assertEqual(w.ask(b'pcm'),data['result'])
            self.assertEqual(w.ask(b'pcm'),data['result'])
            cpu.assert_called_once()
        self.assertEqual(w.provider,'vulkan')
    def test_order_and_audio_only(self):
        import rag
        import video3
        db, api = Mock(), Mock()
        stages = []
        def stage(label):
            def call(*args):
                stages.append(label)
                if label == 'voice':
                    return [], None
                return []
            return call
        api.transcribe_batch.side_effect = stage('voice')
        api.align_batch.side_effect = stage('align')
        with patch.object(video3,'frames_batch',stage('frames')), patch.object(video3,'associate',stage('associate')):
            db.execute.return_value.fetchone.return_value = (1,)
            self.assertEqual(rag.media_pipeline(db,None,api), [])
            self.assertEqual(stages, ['voice','frames','align','associate'])
            stages.clear()
            db.execute.return_value.fetchone.return_value = None
            rag.media_pipeline(db,None,api)
            self.assertEqual(stages, ['voice','align'])

    def test_abort_releases(self):
        import sqlite3
        db = sqlite3.connect(':memory:')
        try:
            db.execute('create table media_slot(path text,state text)')
            db.execute('create table media_info(path text,h text,mtime int,bytes int,body text)')
            db.execute("insert into media_slot values('a','done')")
            db.execute("insert into media_info values('a','h',1,2,'{}')")
            db.commit()
            with patch.object(speech, 'Worker') as make:
                with self.assertRaises(InterruptedError):
                    speech.transcribe_batch(db,Mock(side_effect=InterruptedError))
                make.return_value.close.assert_called_once()
        finally:
            db.close()
