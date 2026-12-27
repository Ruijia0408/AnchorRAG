"""Isolated, optional DirectML forced alignment. Main ORT installation stays untouched."""
import ctypes as ct
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import sysconfig
import tempfile
import threading
import time
import uuid
import zipfile

from dbcore import BACKGROUND, ENGINE, ROOT, read_json, write_json

WHEELS = {
    "cp312": [
        "onnxruntime_directml-1.24.4-cp312-cp312-win_amd64.whl",
        25111930,
        "f2ecb68b7b7b259d2ef3112ae760149f9b5a1e7c0fbb73d539da6250a648a614",
        "https://files.pythonhosted.org/packages/88/ea/33814eb0ec96775eda4c1d30b0d86e91d7d2cd0d84c66d3915aef0e06fa3/onnxruntime_directml-1.24.4-cp312-cp312-win_amd64.whl"
    ],
    "cp313": [
        "onnxruntime_directml-1.24.4-cp313-cp313-win_amd64.whl",
        25112253,
        "2f1031cb2281e5b27cca9efe0b9399317c7286e4d226f7a79d4ab79bbd94d19e",
        "https://files.pythonhosted.org/packages/60/53/2bd2696fac19cf8ca55496a0bcfe431f3aff9579eabbb0e231dc238acf6f/onnxruntime_directml-1.24.4-cp313-cp313-win_amd64.whl"
    ],
    "cp314": [
        "onnxruntime_directml-1.24.4-cp314-cp314-win_amd64.whl",
        25571098,
        "51d86bb949488e572b00422f344990a4a81d982416d73b6c0e4ced2bcd423d19",
        "https://files.pythonhosted.org/packages/b7/04/816932a3ade867a687e406716ca76e0774c6b921545b45818e3ebfcc54ce/onnxruntime_directml-1.24.4-cp314-cp314-win_amd64.whl"
    ]
}
ABI = f'cp{sys.version_info.major}{sys.version_info.minor}'
TARGET = ENGINE / f'align-dml-1.24.4-{ABI}'
DLL = TARGET / 'onnxruntime/capi/DirectML.dll'


def install(cancel, report):
    import components
    import qalign
    if not qalign.ready() or ABI not in WHEELS or sysconfig.get_platform() != 'win-amd64' or sysconfig.get_config_var('Py_GIL_DISABLED'):
        return
    spec = WHEELS[ABI]
    wheel = ENGINE / 'asr-wheels' / spec[0]
    report(spec[0])
    if not components.valid(wheel, spec, True):
        components.fetch(wheel, spec, False, cancel, lambda *_: None)
    with tempfile.TemporaryDirectory(dir=ENGINE) as temp, zipfile.ZipFile(wheel) as archive:
        stage = Path(temp) / 'bin'
        for item in archive.infolist():
            if cancel.is_set():
                raise InterruptedError
            name = Path(item.filename)
            if item.is_dir() or name.is_absolute() or '..' in name.parts:
                continue
            dest = stage / name
            dest.parent.mkdir(exist_ok=True, parents=True)
            with archive.open(item) as src, dest.open('wb') as out:
                shutil.copyfileobj(src, out)
        if not (stage / DLL.relative_to(TARGET)).is_file():
            raise ValueError('缺少 DirectML.dll')
        if not TARGET.exists():
            stage.rename(TARGET)
        else:
            for f in stage.rglob('*'):
                if f.is_file():
                    dest = TARGET / f.relative_to(stage)
                    if not dest.exists() or components.digest(dest) != components.digest(f):
                        dest.parent.mkdir(exist_ok=True, parents=True)
                        f.replace(dest)


def adapters():
    # IDXGIFactory::EnumAdapters order is the device_id convention of DirectML.
    from ctypes import wintypes as wt
    class Desc(ct.Structure):
        _fields_ = [('name', ct.c_wchar * 128), ('ids', wt.UINT * 4),
                    ('memory', ct.c_size_t * 3), ('luid', ct.c_byte * 8)]
    ptr = ct.c_void_p
    def method(obj, index, *args):
        table = ct.cast(obj, ct.POINTER(ct.POINTER(ptr))).contents
        return ct.WINFUNCTYPE(ct.c_long, ptr, *args)(table[index])
    factory = ptr()
    iid = uuid.UUID('7b7166ec-21c7-44ae-b21a-c9ae321ae369').bytes_le
    if ct.WinDLL('dxgi').CreateDXGIFactory(iid, ct.byref(factory)) != 0:
        return []
    result = []
    try:
        for i in range(16):
            adapter = ptr()
            if method(factory, 7, wt.UINT, ct.POINTER(ptr))(factory, i, ct.byref(adapter)) != 0:
                break
            try:
                desc = Desc()
                if method(adapter, 8, ct.POINTER(Desc))(adapter, ct.byref(desc)) == 0:
                    result.append((i, desc.name, desc.memory[0]))
            finally:
                method(adapter, 2)(adapter)
    finally:
        method(factory, 2)(factory)
    return result


def choose():
    import asr_policy
    import asr_vulkan
    opts = read_json(BACKGROUND / 'asr-runtime.json')
    if not DLL.is_file() or asr_policy.on_battery() or opts.get('provider') == 'cpu' or opts.get('alignment') == 'cpu':
        return None
    card = asr_vulkan.select(asr_vulkan.devices())
    if card and card['memory_free'] >= 4 * 2**30:
        matches = [(idx, name) for idx,name,mem in adapters()
                   if name.strip().casefold() == card['description'].strip().casefold() and mem >= 3500 * 2**20]
        if len(matches) == 1:
            return matches[0]
    return None


def serve(index):
    sys.path.insert(0, str(TARGET))
    import onnxruntime as ort
    import qalign
    if not Path(ort.__file__).resolve().is_relative_to(TARGET.resolve()):
        raise RuntimeError('DirectML runtime unavailable')
    sess = qalign.session(index)
    if sess.get_providers()[0] != 'DmlExecutionProvider':
        raise RuntimeError('DirectML unavailable')
    stream = sys.stdin.buffer
    while header := stream.read(8):
        m,n = struct.unpack('<II', header)
        if m > 32768 or n > 1600000:
            break
        text, offset = json.loads(stream.read(m))
        buf = stream.read(n)
        if len(buf) != n:
            break
        print(json.dumps(qalign.align(sess, buf, text, offset)), flush=True)


class Engine:
    def __init__(self):
        from asr_policy import GpuSlot
        self.slot = GpuSlot()
        self.proc = self.cpu = self.device = None
        self.reason = ''
        self.checked = False
        self.cpu_until = 3
        self.next_check = 0

    def close(self):
        p, self.proc = self.proc, None
        if p:
            try:
                p.stdin.close()
            except OSError:
                pass
            try:
                p.wait(3)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
            p.stdout.close()
        self.slot.release()
        self.cpu = None

    def gpu(self, buf, text, offset):
        import asr_policy
        if asr_policy.on_battery():
            raise RuntimeError('切换到电池')
        if self.proc and time.monotonic() >= self.next_check:
            import asr_vulkan
            if not any(d['description'] == self.device[1] and d['memory_free'] >= 1536 * 2**20
                       for d in asr_vulkan.devices()):
                raise RuntimeError('显存不足')
            self.next_check = time.monotonic() + 20
        if self.proc is None:
            if not self.slot.acquire():
                raise RuntimeError('GPU 暂不可用')
            self.proc = subprocess.Popen(
                [sys.executable, '-B', '-X', 'utf8', str(ROOT / 'align_dml.py'), str(self.device[0])],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW)
            self.next_check = time.monotonic() + 20
        meta = json.dumps([text,offset], ensure_ascii=False).encode()
        p = self.proc
        timer = threading.Timer(90,p.kill)
        timer.start()
        try:
            p.stdin.write(struct.pack('<II',len(meta),len(buf)) + meta + buf)
            p.stdin.flush()
            return json.loads(p.stdout.readline(2**20))
        finally:
            timer.cancel()

    def align(self, buf, text, offset, pending):
        import qalign
        if not 16000 <= len(buf) <= 1600000 or len(text) > 2048 or not text.strip():
            return []
        start = time.monotonic()
        items = None
        try:
            if not self.checked and pending > self.cpu_until:
                self.checked = True
                from auto_tune import prefer_gpu
                self.device = choose()
                if not self.device:
                    self.reason = 'CPU 设置、供电、组件或显存条件'
                elif not prefer_gpu(self.device, pending):
                    self.device = None
                    self.checked = False
                    self.cpu_until = pending
                    self.reason = '本机校准结果优先 CPU'
                else:
                    self.cpu = None
            elif not self.checked and pending < 4:
                self.reason = '短任务'
            if self.device:
                items = self.gpu(buf, text, offset)
                if not items:
                    items = None
                    self.reason = '时间戳未通过验证，CPU 复核'
                else:
                    self.reason = self.device[1]
        except InterruptedError:
            raise
        except (OSError, ValueError, RuntimeError, TypeError, KeyError, subprocess.SubprocessError) as exc:
            self.reason = 'DirectML 回退 · ' + type(exc).__name__
            self.close()
            self.device = None
        backend = 'DirectML' if items else 'CPU'
        if items is None:
            if self.cpu is None:
                self.cpu = qalign.session()
            items = qalign.align(self.cpu, buf, text, offset)
        try:
            write_json(BACKGROUND/'alignment-status.json',dict(provider=backend,reason=self.reason,
                elapsed=round(time.monotonic()-start,3), words=len(items),time=time.strftime('%Y-%m-%d %H:%M:%S')))
        except OSError:
            pass
        return items


if __name__ == '__main__':
    serve(int(sys.argv[1]))
