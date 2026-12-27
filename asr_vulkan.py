"""Pinned speech.cpp Vulkan worker. No server, no media paths, no global DLL changes."""
import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import tempfile
import time
import zipfile

from dbcore import ENGINE, MODELS
from model_manifest import FILES

ZIP, MODEL = FILES['asr_gpu']
EXE = ENGINE / 'asr-vulkan-0.20.1' / 'speech.exe'
WEIGHTS = MODELS / MODEL[0]
GIB = 2**30


def dedicated_mb():
    import winreg
    path = r'SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}'
    sizes = []
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as root:
        for i in range(winreg.QueryInfoKey(root)[0]):
            try:
                with winreg.OpenKey(root, winreg.EnumKey(root, i)) as key:
                    size = winreg.QueryValueEx(key, 'HardwareInformation.qwMemorySize')[0]
                    if isinstance(size, int):
                        sizes.append(size // 2**20)
            except OSError:
                continue
    return max(sizes, default=0)


def windows_load(exclude=()):
    """Windows GPU engine counters also work without nvidia-smi."""
    import win32pdh as pdh
    total = dedicated_mb()
    q = pdh.OpenQuery()
    try:
        engines = pdh.AddEnglishCounter(q, r'\GPU Engine(*)\Utilization Percentage')
        memory = pdh.AddEnglishCounter(q, r'\GPU Adapter Memory(*)\Dedicated Usage')
        pdh.CollectQueryData(q)
        time.sleep(.25)
        pdh.CollectQueryData(q)
        usage = pdh.GetFormattedCounterArray(engines, pdh.PDH_FMT_DOUBLE)
        allocated = pdh.GetFormattedCounterArray(memory, pdh.PDH_FMT_DOUBLE)
        if exclude and not any(k.partition('_luid_')[0] in exclude and v > 0
                               for k, v in usage.items()):
            raise ValueError('No active worker GPU counters')
        loads = {}
        for key, value in usage.items():
            pid, _, engine = key.partition('_luid_')
            if pid in exclude:
                continue
            loads[engine] = loads.get(engine, 0) + max(0, value)
        busy = min(100, round(max(loads.values(), default=0)))
        if total < 3500:
            import psutil
            free = psutil.virtual_memory().available // 2**20
        else:
            free = max(0, total - int(sum(allocated.values()) / 2**20))
        return busy, free
    finally:
        pdh.CloseQuery(q)


def recommended():
    """Avoid large downloads on machines without a dedicated adapter."""
    if os.name != 'nt' or os.environ.get('PROCESSOR_ARCHITECTURE', '').upper() != 'AMD64':
        return False
    try:
        return dedicated_mb() >= 3500
    except OSError:
        return False


def install():
    import components
    archive = MODELS / ZIP[0]
    if not components.valid(archive, ZIP, True):
        raise ValueError('GPU 引擎校验失败')
    ENGINE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ENGINE) as tmp, zipfile.ZipFile(archive) as z:
        stage = Path(tmp) / 'bin'
        stage.mkdir()
        for item in z.infolist():
            if re.fullmatch(r'speech\.exe|[\w.-]+\.dll', item.filename):
                with z.open(item) as src, (stage / item.filename).open('wb') as dst:
                    shutil.copyfileobj(src, dst)
        for name in ['speech.exe', 'speech.dll', 'ggml-vulkan.dll']:
            if not (stage / name).is_file():
                raise ValueError('GPU 组件不完整')
        if not EXE.parent.exists():
            stage.rename(EXE.parent)
        else:
            for f in sorted(stage.iterdir(), key=lambda p: p.suffix == '.exe'):
                dest = EXE.parent / f.name
                if not dest.exists() or components.digest(f) != components.digest(dest):
                    f.replace(dest)


def devices():
    out = sp.check_output([str(EXE), 'devices', '--json'], cwd=EXE.parent,
                          creationflags=sp.CREATE_NO_WINDOW, timeout=10, stderr=sp.DEVNULL)
    return json.loads(out)['devices']


def select(rows):
    eligible = [r for r in rows if r['kind'] == 'gpu' and re.fullmatch(r'Vulkan\d+', r['name'])
                and r['memory_free'] >= 3 * GIB and r['memory_total'] >= 3.5 * GIB]
    return max(eligible, key=lambda r: r['memory_free'], default=None)


def candidate(model):
    from asr_policy import on_battery, BACKGROUND, read_json
    opts = read_json(BACKGROUND / 'asr-runtime.json')
    if model != '0.6B' or not EXE.is_file() or not WEIGHTS.is_file() or on_battery():
        return None
    if isinstance(opts, dict) and opts.get('provider') in ('cpu', 'cuda'):
        return None
    if WEIGHTS.stat().st_size != MODEL[1]:
        return None
    return select(devices())


def start(device, threads):
    return sp.Popen([str(EXE), 'worker', str(WEIGHTS), '--device', device['name'],
                     '--threads', str(threads)], cwd=EXE.parent, stdin=sp.PIPE,
                    stdout=sp.PIPE, stderr=sp.DEVNULL, creationflags=sp.CREATE_NO_WINDOW)


def read(proc):
    line = proc.stdout.readline(2**20)
    if not line:
        raise RuntimeError('Vulkan worker exited')
    return json.loads(line)


class ReviewNeeded(RuntimeError):
    """Completed request that needs a second opinion, not a device fault."""


def run(proc, raw, first, device):
    import numpy as np
    from asr_worker import failure
    if first:
        ready = read(proc)
        if ready.get('type') != 'ready' or ready.get('protocol') != 4:
            raise RuntimeError('Vulkan worker protocol')
        info = ready['model']
        if info['device'] != device or info['architecture'] != 'qwen3-asr':
            raise RuntimeError('Vulkan worker protocol')
    begin = time.monotonic()
    pcm = (np.clip(np.frombuffer(raw, dtype='<f4'), -1, 1) * 32767).astype('<i2')
    for seq, pos in enumerate(range(0, len(pcm), 32000)):
        chunk = base64.b64encode(pcm[pos:pos+32000].tobytes()).decode('ascii')
        proc.stdin.write(json.dumps(dict(type='chunk', id='a', seq=seq, pcm=chunk)).encode() + b'\n')
    proc.stdin.write(b'{"type":"transcribe","id":"a","sample_rate":16000}\n')
    proc.stdin.flush()
    while True:
        reply = read(proc)
        if reply.get('type') != 'progress':
            break
    if reply.get('type') == 'end' and reply.get('stop') == 'model_limit' and reply.get('id') == 'a':
        raise ReviewNeeded('Vulkan token limit')
    if reply.get('type') != 'end' or reply.get('stop') != 'complete':
        raise RuntimeError('Vulkan inference incomplete')
    if reply.get('id') != 'a' or not isinstance(reply.get('text'), str):
        raise RuntimeError('Vulkan invalid response')
    text = reply['text'].strip()
    if failure(text, next(MODELS.glob('sherpa-onnx-qwen3-asr-0.6B-int8*/tokenizer'), None)):
        raise ReviewNeeded('Vulkan result needs CPU review')
    return dict(result=[text, text, '', []], elapsed=time.monotonic()-begin)
