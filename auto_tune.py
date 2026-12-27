"""Idle-only local calibration. Probes use fixed synthetic inputs, never library files."""
import hashlib
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time

import psutil
import asr_policy as policy
from dbcore import BACKGROUND, MODELS, ROOT, read_json, write_json

TASKS = ('bge', 'rank', 'align', 'dml')
TTL = 30 * 86400
GIB = 2**30


def path(task):
    return BACKGROUND / ('auto-tune-' + task + '.json')


def signature(task):
    import align_dml
    folder = MODELS / 'Qwen3-ForcedAligner-0.6B-INT8'
    files = ([MODELS / (task + ext) for ext in ('.onnx', '.json')]
             if task in ('bge', 'rank') else
             [folder / 'forced_aligner.onnx', folder / 'forced_aligner.onnx.data', folder / 'validated.txt'])
    if task == 'dml':
        files.append(align_dml.DLL)
    runtimes = [ROOT/'packages', Path(sys.prefix)/'Lib/site-packages']
    files.extend(f for base in runtimes if (f := base/'onnxruntime/capi/onnxruntime.dll').is_file())
    stamps = []
    for f in files:
        try:
            s = f.stat()
            stamps.append((s.st_size, s.st_mtime_ns))
        except OSError:
            return None
    key = (1, task, stamps, sys.version_info[:2], os.getenv('PROCESSOR_IDENTIFIER'),
           policy.physical_cores(), psutil.cpu_count(), psutil.virtual_memory().total)
    if task == 'dml':
        try:
            key += (align_dml.adapters(),)
        except (OSError, ValueError, AttributeError):
            return None
    return hashlib.sha256(repr(key).encode()).hexdigest()


def result(task):
    row = read_json(path(task))
    if not isinstance(row, dict) or not row.get('key'):
        return {}
    try:
        if 0 <= time.time() - row['time'] < TTL and row['key'] == signature(task):
            if type(row['threads']) is int and 1 <= row['threads'] <= 8 and all(
                    0 < row[k] < 120 and math.isfinite(row[k]) for k in ('latency', 'startup')):
                return row
    except (TypeError, KeyError, ValueError, OSError, OverflowError):
        pass
    return {}


def threads(task, limit):
    if limit <= 1 or policy.on_battery():
        return limit
    return min(limit, result(task).get('threads', limit))


def prefer_gpu(device, pending):
    cpu, gpu = result('align'), result('dml')
    if not cpu or not gpu or gpu.get('adapter') != device[1]:
        return True  # retain existing eligibility rules until measured
    saving = cpu['latency'] - gpu['latency']
    return saving >= .1 * cpu['latency'] and (pending - 1) * saving > gpu['startup'] - cpu['startup']


def candidates(limit):
    return sorted({limit, max(1, limit // 2), min(2, limit)})


def select(rows):
    fastest = min(r['latency'] for r in rows)
    return min((r for r in rows if r['latency'] <= fastest * 1.07), key=lambda r:r['threads'])


def benchmark(task, device=None):
    import numpy as np
    import onnxruntime as ort
    import qalign
    if task in ('align','dml'):
        _, feed = qalign.inputs(bytes(64000 * 8), '自动测试语音时间对齐性能')
    else:
        from tokenizers import Tokenizer
        tok = Tokenizer.from_file(str(MODELS / (task + '.json')))
        body = '春天的气温逐渐升高，白昼时间变长。' * 14
        ids = tok.encode('春天有什么变化', body).ids if task == 'rank' else tok.encode(body).ids
        x = np.array([ids], dtype=np.int64)
        feed = {'input_ids': x, 'attention_mask': np.ones_like(x)}
    limit = qalign.alignment_threads(device)
    rows = []
    for n in ([limit] if device else candidates(limit)):
        start = time.perf_counter()
        if task in ('align','dml'):
            session = qalign.session(device[0] if device else None, probe_threads=n)
        else:
            opt = ort.SessionOptions()
            opt.intra_op_num_threads = n
            opt.inter_op_num_threads = 1
            opt.add_session_config_entry('session.intra_op.allow_spinning', '0')
            session = ort.InferenceSession(str(MODELS / (task + '.onnx')),opt,providers=['CPUExecutionProvider'])
        if device and session.get_providers()[0] != 'DmlExecutionProvider':
            raise RuntimeError('DirectML unavailable')
        values = session.run(None, feed)[0]
        startup = time.perf_counter() - start
        if not np.isfinite(values).all():
            raise ValueError('nonfinite probe')
        samples = []
        for _ in range(3):
            start = time.perf_counter()
            session.run(None, feed)
            samples.append(time.perf_counter() - start)
        rows.append(dict(threads=n, latency=statistics.median(samples), startup=startup))
        del session, values
    return dict(select(rows), trials=rows, adapter=device[1] if device else None)


def probe(task):
    import align_dml
    key = signature(task)
    if not key or policy.on_battery():
        return 2
    device = None
    slot = policy.GpuSlot()
    try:
        if task == 'dml':
            device = align_dml.choose()
            if not device or not slot.acquire():
                return 2
            sys.path.insert(0, str(align_dml.TARGET))
        sys.path.insert(1 if device else 0, str(ROOT / 'packages'))
        data = benchmark(task, device)
        if key == signature(task) and not policy.on_battery():
            write_json(path(task), dict(data, key=key, time=time.time()))
            return 0
        return 2
    finally:
        slot.release()


_retry = {}


def idle_step(checkpoint, python, report):
    """One bounded probe per synchronized idle cycle. A failed driver cannot kill the watcher."""
    ram = psutil.virtual_memory()
    if policy.on_battery() or ram.available < (4 if ram.total < 10 * GIB else 5) * GIB:
        return
    now = time.monotonic()
    for task in TASKS:
        if now < _retry.get(task, 0) or not signature(task) or result(task):
            continue
        if task == 'dml':
            opts = read_json(BACKGROUND / 'asr-runtime.json')
            if not result('align') or not isinstance(opts, dict):
                continue
            if opts.get('provider') == 'cpu' or opts.get('alignment') == 'cpu':
                continue
            import asr_vulkan
            if not asr_vulkan.EXE.is_file():
                continue
        checkpoint()
        report('正在自动校准计算性能', phase=task)
        _retry[task] = now + 3600
        with subprocess.Popen([python,'-X','utf8',str(ROOT/'auto_tune.py'),task],
                cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS) as proc:
            try:
                while proc.poll() is None:
                    checkpoint()
                    if time.monotonic() - now > 90 or psutil.virtual_memory().available < 1536 * 2**20:
                        return
                    time.sleep(.3)
                if proc.returncode == 2:
                    _retry[task] = now + 1800
                elif proc.returncode == 0:
                    _retry[task] = 0
            except InterruptedError:
                _retry[task] = 0
            finally:
                if proc.poll() is None:
                    proc.kill()
        return


if __name__ == '__main__' and sys.argv[-1] in TASKS:
    sys.exit(probe(sys.argv[-1]))
