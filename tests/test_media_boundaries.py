"""Offline contracts for media workers, timeline compatibility and input changes."""
import io
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import align_dml
import inference_runtime as runtime
import localvision
import media_decode
import source
import speech
import video_evidence
import vision_backend


class WorkerLifecycle(unittest.TestCase):
    def test_stalled_exit_reaps_process_and_closes_streams(self):
        proc = Mock(stdin=io.BytesIO(), stdout=io.BytesIO())
        proc.wait.side_effect = [subprocess.TimeoutExpired('worker', 3), 0]
        runtime.stop_process(proc)
        proc.kill.assert_called_once()
        self.assertTrue(proc.stdin.closed and proc.stdout.closed)
        self.assertEqual(proc.wait.call_count, 2)

    def test_deadline_kills_and_joins(self):
        proc = Mock()
        with patch('inference_runtime.threading.Timer') as timer:
            timer.return_value.start.side_effect = lambda: timer.call_args.args[1]()
            with self.assertRaises(TimeoutError), runtime.request_deadline(proc, 90):
                raise BrokenPipeError()
            timer.return_value.join.assert_called_once()
            proc.kill.assert_called_once()

    def test_cancel_is_not_timeout(self):
        with patch('inference_runtime.threading.Timer') as timer:
            with self.assertRaises(InterruptedError), runtime.request_deadline(Mock(), 1):
                raise InterruptedError()
            timer.return_value.cancel.assert_called_once()
            timer.return_value.join.assert_called_once()

    def test_custom_backend_reuses_worker(self):
        backend = Mock()
        worker = speech.Worker(backends={'cpu': backend})
        worker._run(b'first')
        worker._run(b'next')
        backend.start.assert_called_once_with(worker)
        self.assertEqual([c.args[1:3] for c in backend.decode.call_args_list],
                         [(b'first', True), (b'next', False)])
        worker.close()

    def test_asr_start_releases_slot(self):
        backend = Mock()
        backend.start.side_effect = OSError()
        worker = speech.Worker(backends={'test': backend})
        worker.slot = Mock()
        worker.provider = 'test'
        with self.assertRaises(OSError):
            worker._run(b'')
        worker.slot.release.assert_called_once()

    def test_cleanup_includes_standby_after_error(self):
        worker = speech.Worker()
        worker.slot = Mock()
        worker.proc, worker.baseline_proc = Mock(), Mock()
        standby = worker.baseline_proc
        worker._stop = Mock(side_effect=[OSError(), None])
        with self.assertRaises(OSError):
            worker.close()
        worker._stop.assert_called_with(standby)
        worker.slot.release.assert_called_once()
        self.assertIsNone(worker.baseline_proc)

    def test_gpu_failure_returns_cpu_result(self):
        worker = speech.Worker()
        worker.slot, worker.guard = Mock(), Mock()
        worker.provider, worker.trial = 'cuda', False
        worker._available = Mock(return_value=True)
        worker._run = Mock(side_effect=[TimeoutError(), dict(result='verified', elapsed=1)])
        with patch('asr_policy.report'):
            self.assertEqual(worker.ask(b'audio'), 'verified')
        self.assertEqual(worker.provider, 'cpu')
        worker.slot.release.assert_called_once()

    def test_cancel_device_selection(self):
        worker = speech.Worker()
        with patch('asr_vulkan.candidate', side_effect=InterruptedError), self.assertRaises(InterruptedError):
            worker._choose(Mock())

    @unittest.skipUnless(sys.platform == 'win32', 'DirectML')
    def test_alignment_start_releases_slot(self):
        engine = align_dml.Engine()
        engine.slot, engine.device = Mock(), (0, 'test')
        with patch('asr_policy.on_battery', return_value=False), \
                patch('align_dml.subprocess.Popen', side_effect=OSError), self.assertRaises(OSError):
            engine.gpu(b'', '', 0)
        engine.slot.release.assert_called_once()

    def test_vision_cancel_clears_session(self):
        batch = localvision.Batch('4B')
        batch.slot, batch.token, batch.port = Mock(), 'temporary', 1
        batch._ensure_server = Mock(side_effect=InterruptedError)
        with self.assertRaises(InterruptedError):
            batch.qwen(None)
        batch.slot.release.assert_called_once()
        self.assertFalse(batch.token or batch.port or batch.failed)

    def test_vision_grammar_retry_only_for_unsupported_format(self):
        detail = dict(prompt='test', grammar='rule', schema={'type': 'object'})
        request = Mock(side_effect=[RuntimeError('400'), {'choices': ['ok']}])
        self.assertEqual(vision_backend.complete(request, None, detail), 'ok')
        payload = request.call_args.args[1]
        self.assertNotIn('grammar', payload)
        self.assertEqual(payload['response_format']['schema'], detail['schema'])
        failed = Mock(side_effect=RuntimeError('500'))
        with self.assertRaises(RuntimeError):
            vision_backend.complete(failed, None, detail)
        failed.assert_called_once()

    def test_diagnostics_keep_recovery_signals_only(self):
        reason = vision_backend.failure_reason
        self.assertEqual(reason(RuntimeError('private text')), 'RuntimeError')
        self.assertEqual(reason(RuntimeError('400')), '400')
        self.assertEqual(reason(TimeoutError()), 'timed out')


class MediaContracts(unittest.TestCase):
    def test_legacy_and_current_grids(self):
        self.assertEqual(speech.resume_windows([], 30000, set()), [(0, 24000), (23100, 30000)])
        self.assertEqual(speech.resume_windows([], 30000, {(0, 22000)}),
                         [(0, 22000), (21100, 30000)])
        with self.assertRaises(ValueError):
            speech.resume_windows([], 30000, {(1, 20000)})

    def test_subtitle_clips_at_duration(self):
        with patch.object(speech, 'run', return_value=b'1\n00:00:01,003 --> 00:00:03,001\n<i>A</i>'):
            self.assertEqual(speech.subtitles(Path('a.srt'), 0, 2077), [(1003, 2077, '<i>A</i>')])

    def test_failed_track_keeps_warning(self):
        with patch.object(speech, 'sidecars', return_value=[]), \
                patch.object(speech, 'subtitles', side_effect=subprocess.TimeoutExpired('test', 1)):
            result = speech.timeline(Path('a.mkv'), {'subtitles': [{'index': 3}]}, 2000)
        self.assertEqual(result, ([], '无可用字幕', ['内嵌字幕轨 3 无可用文字，已回退']))

    @unittest.skipUnless(sys.platform == 'win32', 'Windows subprocess flags')
    def test_cover_is_not_a_video_track(self):
        data = b'{"streams":[{"codec_type":"video","disposition":{"attached_pic":1}}]}'
        with patch.object(media_decode, 'exe'), patch('media_decode.subprocess.run', return_value=Mock(stdout=data)):
            with self.assertRaisesRegex(ValueError, '无可用音视频轨道'):
                media_decode.probe(Path('sample.mp4'))

    def test_adjacent_duplicates_preserve_warning(self):
        import video3
        rows = [(t, t, 'frame', '', 'Slide', warning, None)
                for t, warning in [(0, ''), (250, ''), (500, '不清')]]
        text = video3.render_rows(rows, {})['text']
        self.assertEqual(text.splitlines(), ['0s 画面 Slide', '0.5s 画面 Slide ⚠不清'])

    def test_frame_selection_excludes_end(self):
        import frame_selection
        frames = [0] * 8 + [1] * 4 + [0] * 2
        def metric(a, b):
            return (0, 0, 0) if a == b else (1, 1, 100)
        with patch.object(frame_selection, 'metric', metric):
            selected = list(frame_selection.select(frames, 0, 3000))
        self.assertEqual(selected, [(0, '开场', 0), (2000, '页面切换', 1)])

    def test_hints_separate_from_original(self):
        raw = 'A [视觉主体：B]'
        out = {'segments': [dict(source='frame', start_ms=2050, text=raw)]}
        video_evidence.annotate_raw(out)
        self.assertEqual(out['segments'][0]['text'], raw)
        self.assertEqual(out['visual_hints'][0]['time_ms'], 2050)
        self.assertEqual(video_evidence.separate_hints({}, 2050, raw), 'A')


class RapidInputChanges(unittest.TestCase):
    def test_identical_revision_different_short_content(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root, 'sample.txt')
            path.write_bytes(b'abc')
            with patch.object(source, 'revision', return_value=source.revision(path)):
                first = source.key(path)
                path.write_bytes(b'def')
                self.assertNotEqual(source.key(path), first)

    @unittest.skipUnless(sys.platform == 'win32', 'Windows notification')
    def test_notification_changes_stamp_even_with_same_directory_times(self):
        import control
        import win32event
        with tempfile.TemporaryDirectory() as root, \
                patch.multiple(control, DOC=Path(root), _watch=object(), _watch_root=Path(root),
                               _watch_started=time.monotonic(), _watch_generation=0, snapshots={}), \
                patch('win32event.WaitForSingleObject', side_effect=[win32event.WAIT_TIMEOUT,
                                                                     win32event.WAIT_OBJECT_0]), \
                patch('win32file.FindNextChangeNotification') as rearm:
            self.assertNotEqual(control.stamp()[-1], control.stamp()[-1])
            rearm.assert_called_once()
