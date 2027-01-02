"""Machine-local scheduling. Keep tuning outside the transcription cache key."""
from functools import lru_cache
import os
from pathlib import Path
import time

import psutil

from dbcore import BACKGROUND, read_json, write_json


def threads(cores, available_gb, battery, ceiling=6):
    # Reserve headroom for interactive work and memory bandwidth.
    budget = max(1, cores // 2)
    if battery or available_gb < 4:
        budget = min(budget, 2)
    elif available_gb < 8:
        budget = min(budget, 3)
    return max(1, min(budget, ceiling, 4))


def on_battery():
    try:
        battery = psutil.sensors_battery()
        return battery is not None and not battery.power_plugged
    except (OSError, AttributeError, NotImplementedError):
        return False


@lru_cache(maxsize=1)
def physical_cores():
    return psutil.cpu_count(logical=False) or max(1, (os.cpu_count() or 2) // 2)


def cpu_threads():
    cores = physical_cores()
    try:
        cores = min(cores, len(psutil.Process().cpu_affinity()))
    except (AttributeError, psutil.Error, OSError):
        pass
    cfg = read_json(BACKGROUND / 'asr.json')
    opts = read_json(BACKGROUND / 'asr-runtime.json')
    try:
        limit = int(opts.get('threads', cfg.get('threads', 4)))
    except (TypeError, ValueError, AttributeError):
        limit = 4
    return threads(cores, psutil.virtual_memory().available / 2**30, on_battery(), limit)


class GpuSlot:
    """One heavy model per Windows data root. Never queue while holding a DB lock."""
    def __init__(self):
        self.handle = None

    def acquire(self):
        if self.handle is not None:
            return True
        if os.name != 'nt' or on_battery():
            return False
        import msvcrt
        try:
            f = (BACKGROUND / 'inference-gpu.lock').open('a+b')
        except OSError:
            return False
        try:
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            f.close()
            return False
        self.handle = f
        return True

    def release(self):
        if self.handle is not None:
            self.handle.close()
            self.handle = None


def gpu_room(model, active=False):
    from vision_backend import detect_gpu
    _, _, free = detect_gpu(force=True)
    # Leave a reserve after loading. Only the first adapter is probed.
    reserve = 2048
    return free >= reserve + (0 if active else (3072 if model == '0.6B' else 6144))


def cuda_candidate(py, model):
    opts = read_json(BACKGROUND / 'asr-runtime.json')
    if isinstance(opts, dict) and opts.get('provider') == 'cpu':
        return False, '已指定 CPU'
    if on_battery():
        return False, '电池供电'
    root = Path(py).parent
    dll = 'onnxruntime_providers_cuda.dll'
    if psutil.virtual_memory().available < 4 * 2**30:
        return False, '可用内存不足以试转'
    if not any((p / dll).is_file() for p in (
        root, root.parent / 'Lib/site-packages/sherpa_onnx/lib',
        root / 'Lib/site-packages/sherpa_onnx/lib')):
        return False, '语音环境未检测到 CUDA 组件'
    if os.environ.get('CUDA_VISIBLE_DEVICES') not in (None, '0') or not gpu_room(model):
        return False, '显卡不可确认或空闲显存不足'
    return True, '等待实测'


def asus_temperature():
    """Read ASUS System Control Interface CPU DSTS only, with zero access rights."""
    import struct
    import winreg
    import win32file

    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'HARDWARE\DESCRIPTION\System\BIOS') as key:
        vendor = winreg.QueryValueEx(key, 'SystemManufacturer')[0].upper()
    if not vendor.startswith('ASUS'):
        return None
    handle = win32file.CreateFile(r'\\.\ATKACPI', 0, 3, None, 3, 0, None)
    try:
        query = struct.pack('<4sIII', b'DSTS', 8, 0x00120094, 0)
        data = win32file.DeviceIoControl(handle, 0x0022240C, query, 16)
        if len(data) >= 4:
            value = int.from_bytes(data[:4], 'little') - 65536
            if 5 < value < 120:
                return value
    finally:
        handle.Close()


def sensor():
    for name, read in [('ASUS ACPI', asus_temperature),
                       ('Hardware Monitor', wmi_temperature)]:
        try:
            value = read()
            if value is not None:
                return {'name': name, 'value': value}
        except Exception:
            continue
    return {'name': '', 'value': None}


def cpu_temperature():
    return sensor()['value']


def wmi_temperature():
    """Only accept named CPU sensors, never ACPI chassis zones."""
    try:
        import pythoncom
        import win32com.client
        pythoncom.CoInitialize()
        try:
            for namespace in ('LibreHardwareMonitor', 'OpenHardwareMonitor'):
                try:
                    wmi = win32com.client.GetObject('winmgmts:root/' + namespace)
                    rows = wmi.ExecQuery("SELECT * FROM Sensor WHERE SensorType='Temperature'")
                    values = [float(r.Value) for r in rows if r.Value is not None
                              and 'cpu' in str(r.Parent).lower()
                              and any(k in str(r.Name).lower() for k in ('package', 'core', 'tctl', 'tdie'))
                              and 5 < float(r.Value) < 120]
                    if values:
                        return max(values)
                except pythoncom.com_error:
                    continue
        finally:
            pythoncom.CoUninitialize()
    except Exception:
        pass
    return None


class Guard:
    def __init__(self):
        self.temp = None
        opts = read_json(BACKGROUND / 'asr-runtime.json')
        self.observe = isinstance(opts, dict) and opts.get('temperature') == 'monitor'
        self.hot_samples = 0
        self.next_check = 0
        self.last = time.monotonic()

    def wait(self):
        now = time.monotonic()
        if now >= self.next_check:
            self.temp = cpu_temperature()
            self.next_check = now + (5 if self.temp is not None else 60)
            self.hot_samples = self.hot_samples + 1 if (self.temp or 0) >= 80 else 0
        temp = 0 if self.observe or self.hot_samples < 3 else (self.temp or 0)
        if temp >= 95:
            # Exit at a resumable boundary even if a sensor gets stuck.
            for _ in range(15):
                if (BACKGROUND / 'paused').exists():
                    raise InterruptedError('用户已暂停')
                time.sleep(2)
                self.temp = cpu_temperature()
                if self.temp is not None and self.temp <= 85:
                    self.hot_samples = 0
                    temp = 0
                    break
            else:
                raise InterruptedError('CPU 高温，已保留进度，请降温后继续')
        elapsed = max(0, now - self.last)
        ratio = 1 if temp >= 90 else .35 if temp >= 85 else .15 if temp >= 80 else 0
        if on_battery() or psutil.cpu_percent() > 85:
            ratio = max(.25, ratio)
        if ratio:
            time.sleep(min(5, elapsed * ratio))
        self.last = time.monotonic()


def report(provider, count, reason, temp, seconds, duration):
    try:
        write_json(BACKGROUND / 'asr-status.json', dict(
            time=time.strftime('%Y-%m-%d %H:%M:%S'), provider=provider, threads=count,
            reason=reason, temperature=temp, seconds=round(seconds, 2),
            duration=round(duration, 2)))
    except OSError:
        pass
