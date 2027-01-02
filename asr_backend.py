"""Speech worker protocols and per-batch device negotiation."""
from __future__ import annotations

import json
import os
import struct
import subprocess as sp
import sys
from types import MappingProxyType

from dbcore import DATA, ROOT
from inference_runtime import request_deadline, stop_process
from media_timeline import AudioWindow


def compatible(candidate, baseline):
    if len(candidate) != 4 or candidate[2:] != baseline[2:]:
        return False
    # Normalize spacing and terminal sentence punctuation only, retaining numbers and signs.
    def canonical(t):
        return ' '.join(t.split()).rstrip('。.!！?？')
    return canonical(candidate[1]) == canonical(baseline[1])


class PipeBackend:
    """CPU and CUDA share the same length-prefixed float PCM protocol."""
    @staticmethod
    def start(worker):
        env = dict(os.environ, ANCHORRAG_WORKER_PROTOCOL='2',
                   ANCHORRAG_WORKER_DEVICE=worker.provider,
                   ANCHORRAG_WORKER_THREADS=str(worker.threads))
        return sp.Popen(
            [worker.py, '-X', 'utf8', str(ROOT / 'asr_worker.py')],
            stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL, env=env,
            creationflags=sp.CREATE_NO_WINDOW | sp.BELOW_NORMAL_PRIORITY_CLASS)

    @staticmethod
    def decode(proc, raw, first, device):
        proc.stdin.write(struct.pack('<I', len(raw)) + raw)
        proc.stdin.flush()
        result = proc.stdout.readline()
        if not result:
            raise RuntimeError('语音引擎退出或超时')
        return json.loads(result)


class VulkanBackend:
    @staticmethod
    def start(worker):
        import asr_vulkan
        return asr_vulkan.start(worker.device, worker.threads)

    @staticmethod
    def decode(proc, raw, first, device):
        import asr_vulkan
        return asr_vulkan.run(proc, raw, first, device['name'])


DEFAULT_BACKENDS = MappingProxyType({'cpu': PipeBackend, 'cuda': PipeBackend, 'vulkan': VulkanBackend})


class Worker:
    def __init__(self, *, backends=None):
        import asr_policy as policy
        self.backends = DEFAULT_BACKENDS if backends is None else backends
        self.proc = None
        legacy = DATA / 'V1/asr/Scripts/python.exe'
        self.py = os.environ.get('LOCALRAG_ASR_PYTHON') or (str(legacy) if legacy.exists() else sys.executable)
        self.model = policy.read_json(policy.BACKGROUND / 'asr.json').get('model', '0.6B')
        self.threads = policy.cpu_threads()
        self.guard = policy.Guard()
        self.provider = 'cpu'
        self.trial = None
        self.device = None
        self.baseline_proc = None
        self.disagreements = 0
        self.slot = policy.GpuSlot()
        self.audio_window = AudioWindow()
        self.next_probe = 0
        self.reason = '按本机资源分配'

    def close(self):
        active, standby = self.proc, self.baseline_proc
        self.proc = self.baseline_proc = None
        try:
            try:
                self._stop(active)
            finally:
                self._stop(standby)
        finally:
            self.slot.release()

    _stop = staticmethod(stop_process)

    def _run(self, raw):
        backend = self.backends[self.provider]
        first = self.proc is None
        if first:
            if self.provider != 'cpu' and not self.slot.acquire():
                raise RuntimeError('GPU 暂不可用')
            try:
                self.proc = backend.start(self)
            except BaseException:
                self.slot.release()
                raise
        with request_deadline(self.proc, 240):
            return backend.decode(self.proc, raw, first, self.device)

    def _cpu(self, reason):
        previous = self.proc
        self.proc, self.baseline_proc = self.baseline_proc, None
        try:
            self._stop(previous)
        finally:
            self.slot.release()
        self.provider = 'cpu'
        self.reason = reason
        self.trial = False

    def _choose(self, policy):
        import asr_vulkan
        try:
            self.device = asr_vulkan.candidate(self.model)
        except InterruptedError:
            raise
        except (OSError, ValueError, KeyError, TypeError, sp.SubprocessError):
            self.device = None
        if self.device:
            opts = policy.read_json(policy.BACKGROUND / 'asr-runtime.json')
            if isinstance(opts, dict) and opts.get('provider') == 'vulkan':
                self.provider = 'vulkan'
                self.trial = False
                self.reason = self.device['description'] + ' · GPU 优先'
                # candidate() already checked the selected device and current free memory.
                import time
                self.next_probe = time.monotonic() + 20
            else:
                self.trial, self.reason = True, '等待 Vulkan 试转'
        else:
            self.trial, self.reason = policy.cuda_candidate(self.py, self.model)
            if not self.trial and asr_vulkan.EXE.exists() and self.reason != '已指定 CPU':
                self.reason = 'Vulkan 设备、供电、显存或模型不满足条件'

    def _available(self, policy):
        import asr_vulkan
        import time
        if policy.on_battery():
            return False
        if self.provider == 'cuda':
            return policy.gpu_room(self.model, True)
        if time.monotonic() < self.next_probe:
            return True
        self.next_probe = time.monotonic() + 20
        return any(d['name'] == self.device['name'] and d['memory_free'] >= 1536 * 2**20
                   for d in asr_vulkan.devices())

    def ask(self, raw):
        import asr_policy as policy
        import asr_vulkan
        self.guard.wait()
        if self.trial is None:
            self._choose(policy)
        if self.provider == 'cpu':
            count = policy.cpu_threads()
            if count < self.threads:
                self.close()
                self.threads = count
        baseline = None
        if self.provider == 'cpu':
            data = self._run(raw)
            if self.trial and len(raw) >= 3 * 64000 and data['result'][1] and not data['result'][2]:
                self.guard.wait()
                baseline = data
                self.trial = False
                if self.device and policy.psutil.virtual_memory().available >= 5 * 2**30:
                    self.baseline_proc, self.proc = self.proc, None
                else:
                    self.close()
                self.provider = 'vulkan' if self.device else 'cuda'
        if self.provider != 'cpu':
            name = self.device['description'] if self.device else 'CUDA'
            try:
                if not self._available(policy):
                    self._cpu('供电变化或显存不足，已释放 GPU')
                else:
                    data = self._run(raw)
                    if baseline and self.device and data['elapsed'] >= baseline['elapsed'] * .9:
                        # Vulkan driver shader compilation may dominate the first request.
                        if compatible(data['result'], baseline['result']):
                            self.guard.wait()
                            data = self._run(raw)
                    if self.provider == 'cuda' and not data['cuda']:
                        self._cpu('CUDA 未加载')
                    elif baseline:
                        self.next_probe = 0
                        if not self._available(policy):
                            self._cpu('试转后显存不足')
                        elif not compatible(data['result'], baseline['result']):
                            self.disagreements += 1
                            self._cpu('GPU 试转文本有差异，保留 CPU 结果')
                            if self.device and self.disagreements < 3:
                                self.trial = None
                        elif data['elapsed'] >= baseline['elapsed'] * .9:
                            self._cpu('GPU 试转提速不足 10%')
                        else:
                            self._stop(self.baseline_proc)
                            self.baseline_proc = None
                            self.reason = f"{name} · 试转 {baseline['elapsed']/max(.001, data['elapsed']):.1f} 倍速"
            except asr_vulkan.ReviewNeeded:
                if baseline is not None:
                    self._cpu('GPU 试转输出异常，保留 CPU 结果')
                else:
                    # The protocol delivered a terminal event. Keep the healthy GPU for the next segment.
                    cpu = Worker(backends=self.backends)
                    try:
                        data = cpu._run(raw)
                        policy.report('cpu', cpu.threads, '当前片段由 CPU 复核，下段继续 GPU',
                                      self.guard.temp, data['elapsed'], len(raw) / 64000)
                        return data['result']
                    finally:
                        cpu.close()
            except InterruptedError:
                raise
            except (OSError, RuntimeError, ValueError, KeyError, TypeError, sp.SubprocessError):
                self._cpu('GPU 运行失败或结果异常，已回退')
            if self.provider == 'cpu':
                data = baseline or self._run(raw)
        reason = self.reason + (' · Windows 节能调度' if data.get('eco') else '')
        policy.report(self.provider, self.threads, reason, self.guard.temp,
                      data['elapsed'], len(raw) / 64000)
        return data['result']
