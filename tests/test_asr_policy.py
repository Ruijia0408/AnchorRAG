import unittest
from unittest.mock import patch, Mock

import numpy as np

import asr_policy as policy
import asr_worker
import speech


class Scheduling(unittest.TestCase):
    def test_cpu_limits(self):
        for args, expected in [
            ((2, 16, False), 1), ((6, 16, False), 3), ((16, 32, False), 4),
            ((16, 32, True), 2), ((16, 3, False), 2), ((16, 6, False), 3),
            ((16, 32, False, 1), 1)]:
            self.assertEqual(policy.threads(*args), expected)

    def test_retry(self):
        english = ' '.join('example' + str(i) for i in range(35))
        self.assertGreater(len(english), 215)
        with patch.object(asr_worker, 'tokenizer') as tok:
            tok.return_value.encode.return_value = list(range(82))
            self.assertFalse(asr_worker.failure(english))
            tok.return_value.encode.return_value = list(range(218))
            self.assertTrue(asr_worker.failure(english))
        for s in ('', '$LANG', '重复' * 6):
            self.assertTrue(asr_worker.failure(s))
        decode = Mock(side_effect=['', 'one', 'two'])
        result = asr_worker.transcribe(np.ones(80000), decode, None)
        self.assertEqual(result[1], 'one two')
        self.assertEqual(decode.call_count, 3)

    @patch('asr_policy.time.sleep')
    def test_thermal(self, sleep):
        with patch.object(policy, 'cpu_temperature', return_value=96), \
                patch.object(policy, 'on_battery', return_value=False), \
                patch.object(policy.psutil, 'cpu_percent', return_value=10):
            g = policy.Guard()
            g.observe = False
            g.wait()
            g.wait()
            self.assertEqual(g.hot_samples, 1)
            sleep.assert_not_called()
            g.observe = True
            for _ in range(3):
                g.next_check = 0
                g.wait()
            sleep.assert_not_called()
            g.observe = False
            with self.assertRaises(InterruptedError):
                g.wait()

    def test_trial(self):
        cpu = dict(result=['hello', 'hello', '', []], elapsed=2, cuda=False)
        gpu = dict(cpu, elapsed=1, cuda=True)
        for trial, device in [(gpu, 'cuda'), (dict(gpu, elapsed=2), 'cpu'),
                              (dict(gpu, cuda=False), 'cpu'), (RuntimeError(), 'cpu'),
                              (dict(gpu, result=['different']), 'cpu')]:
            with patch.object(policy, 'cuda_candidate', return_value=(True, 'test')), \
                    patch.object(policy, 'gpu_room', return_value=True), \
                    patch.object(policy, 'report'), patch.object(policy.Guard, 'wait'):
                w = speech.Worker()
                w._run = Mock(side_effect=[cpu, trial, cpu])
                self.assertEqual(w.ask(bytes(200000)), cpu['result'])
                self.assertEqual(w.provider, device)
                if device == 'cuda':
                    with patch.object(policy, 'on_battery', return_value=True):
                        self.assertEqual(w.ask(bytes(200000)), cpu['result'])
                        self.assertEqual(w.provider, 'cpu')

    def test_no_double_run_without_cuda(self):
        with patch.object(policy, 'cuda_candidate', return_value=(False, 'test')), \
                patch.object(policy, 'report'), patch.object(policy.Guard, 'wait'):
            w = speech.Worker()
            w._run = Mock(return_value=dict(result=['ok','ok','',[]], elapsed=1))
            w.ask(bytes(200000))
            w._run.assert_called_once()
