import io
import json
import unittest
from unittest.mock import Mock, patch

import asr_policy
import asr_vulkan as vk
import speech


class DeviceTests(unittest.TestCase):
    def test_select(self):
        card = dict(name='Vulkan1', kind='gpu', memory_total=6*vk.GIB, memory_free=4*vk.GIB)
        other = [dict(card, kind='igpu', memory_free=12*vk.GIB),
                 dict(card, memory_free=vk.GIB), dict(card, name='CPU', kind='cpu')]
        self.assertIsNone(vk.select(other))
        self.assertEqual(vk.select(other+[card]), card)
        self.assertEqual(vk.select([card, dict(card, name='Vulkan2', memory_free=5*vk.GIB)])['name'], 'Vulkan2')

    def test_temperature_fallback(self):
        with patch.object(asr_policy, 'asus_temperature', side_effect=OSError()), \
                patch.object(asr_policy, 'wmi_temperature', return_value=77):
            self.assertEqual(asr_policy.sensor()['value'], 77)

    def test_protocol(self):
        ready = dict(type='ready', protocol=4, model=dict(device='Vulkan0', architecture='qwen3-asr'))
        done = dict(type='end', stop='complete', id='a', text='Python 0.01')
        def proc(*msgs):
            return Mock(stdin=io.BytesIO(), stdout=io.BytesIO(
                b''.join(json.dumps(m).encode()+b'\n' for m in msgs)))
        raw = bytes(64000)
        p = proc(ready, dict(type='progress'), done)
        self.assertEqual(vk.run(p, raw, True, 'Vulkan0')['result'][1], done['text'])
        self.assertIn(b'transcribe', p.stdin.getvalue())
        with self.assertRaises(RuntimeError):
            vk.run(proc(ready), raw, True, 'Vulkan1')
        with self.assertRaises(RuntimeError):
            vk.run(proc(dict(done, stop='model_limit')), raw, False, 'Vulkan0')

    @patch('asr_policy.report')
    @patch('asr_policy.Guard.wait')
    @patch('asr_vulkan.candidate', return_value=dict(name='Vulkan0', description='test'))
    @patch('asr_policy.read_json', return_value={'provider':'vulkan'})
    def test_prefer_gpu(self, *_):
        w = speech.Worker()
        w._available = Mock(return_value=True)
        data = dict(result=['ok', 'ok', '', []], elapsed=.1)
        w._run = Mock(side_effect=[data, RuntimeError(), data])
        w.ask(bytes(256000))
        self.assertEqual(w.provider, 'vulkan')
        self.assertEqual(w._run.call_count, 1)
        w.ask(bytes(256000))
        self.assertEqual(w.provider, 'cpu')

    def test_comparison(self):
        def result(t):
            return [t, t, '', []]
        self.assertFalse(speech.compatible(result('Python'), result('PyTorch')))
        self.assertFalse(speech.compatible(result('0.01'), result('0.1')))
        self.assertTrue(speech.compatible(result('hello'), result('hello.')))

    @patch('asr_policy.report')
    @patch('asr_policy.Guard.wait')
    @patch('asr_vulkan.candidate', return_value=dict(name='Vulkan0', description='test'))
    def test_vulkan_fallback(self, *_):
        worker = speech.Worker()
        worker._available = Mock(return_value=True)
        cpu = dict(result=['x', 'x', '', []], elapsed=4)
        other = dict(result=['y', 'y', '', []], elapsed=1)
        gpu = dict(cpu, elapsed=1)
        worker._run = Mock(side_effect=[cpu, other, cpu, gpu, RuntimeError(), cpu])
        raw = bytes(200000)
        self.assertEqual(worker.ask(raw), cpu['result'])
        self.assertEqual(worker.provider, 'cpu')
        worker.ask(raw)
        self.assertEqual(worker.provider, 'vulkan')
        self.assertEqual(worker.ask(raw), cpu['result'])
        self.assertEqual(worker.provider, 'cpu')
