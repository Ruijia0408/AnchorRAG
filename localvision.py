"""Only loopback requests. Lazily started helpers, shut down after a batch."""
from __future__ import annotations

import http.client
import json
import os
import secrets
import socket
import subprocess
import time
from pathlib import Path

from dbcore import DATA as root
from dbcore import MODELS
from inference_runtime import stop_process
from vision_backend import (
    FORMULA_PROMPT, PROMPT_AUDIT, PROMPT_DEFAULT, PROMPT_STRUCTURE,
    complete, detect_gpu, failure_reason, placement, vision_device,
)

base = Path(os.environ.get('LOCALRAG_4B_DIR') or str(MODELS / 'Qwen3.5-4B'))
big = Path(os.environ.get('LOCALRAG_9B_DIR') or str(MODELS / 'Qwen3.5-9B'))

def _resolve_4b_dir() -> Path:
    alt = MODELS / 'Qwen3.5-4B'
    return base if (base / 'Qwen3.5-4B-Q5_K_M.gguf').is_file() else alt


def has_engine() -> bool:
    return (root / 'engine/llama-server.exe').is_file()


def has_4b() -> bool:
    folder = _resolve_4b_dir()
    return (folder / 'Qwen3.5-4B-Q5_K_M.gguf').is_file() and (folder / 'mmproj-F16.gguf').is_file()


def available() -> bool:
    return (big / 'Qwen3.5-9B-Q4_K_M.gguf').is_file() and (big / 'mmproj-F16.gguf').is_file()


def hardware_profile(force: bool = False) -> dict:
    import psutil

    name, total_mb, free_mb = detect_gpu(force=force)
    ram_gb = round(psutil.virtual_memory().total / (1024**3), 1)
    vram_gb = round(total_mb / 1024, 1) if total_mb else 0.0
    if total_mb >= 10000:
        rec, tier = '9B', 'L2'
        reason = f'检测到 {vram_gb:.0f} GB 独显，推荐 Qwen3.5-9B 全显存运行（公式与图表更准）'
    elif total_mb >= 5800:
        rec, tier = '4B', 'L1'
        reason = f'检测到 {vram_gb:.0f} GB 独显，推荐 Qwen3.5-4B 轻量稳速运行'
    else:
        rec, tier = 'off', 'L0'
        reason = '未检测到 6 GB+ 独显，推荐关闭本地视觉（本地检索 + 云端按需看图，零显存压力）'
    return {
        'gpu_name': name,
        'vram_mb': total_mb,
        'free_vram_mb': free_mb,
        'vram_gb': vram_gb,
        'ram_gb': ram_gb,
        'tier': tier,
        'recommended': rec,
        'reason': reason,
        'asr_recommended': '1.7B' if ram_gb >= 24 else '0.6B',
        'has_engine': has_engine(),
        'has_9b': available(),
        'has_4b': has_4b(),
    }


def configured_model() -> str:
    cfg = root / 'Background/vision-model.txt'
    if cfg.exists():
        val = cfg.read_text('utf-8-sig').strip()
        if val in ('auto', '9B', '4B', 'off'):
            return val
    return 'auto'


def default_model() -> str:
    pref = configured_model()
    if pref == 'off':
        return 'off'
    if pref == '9B' and available():
        return '9B'
    if pref == '4B' and has_4b():
        return '4B'
    rec = hardware_profile()['recommended']
    if rec == '9B':
        return '9B' if available() else ('4B' if has_4b() else 'off')
    if rec == '4B':
        return '4B' if has_4b() else ('9B' if available() else 'off')
    return 'off'


def qa_model() -> str:
    if configured_model() == 'off':
        return 'off'
    override = os.environ.get('LOCALRAG_QA_MODEL')
    if override == 'off':
        return 'off'
    if override in ('4B', '9B'):
        return override if (has_4b() if override == '4B' else available()) else 'off'
    return default_model()


class Batch:
    def __init__(self, model: str | None = None, cpu: bool = False):
        from asr_policy import GpuSlot
        self.slot = GpuSlot()
        self.cpu = cpu
        self.model = model or default_model()
        self.procs: list[subprocess.Popen] = []
        self.failed: set[str] = set()
        self.errors: list[str] = []
        self.port: int | None = None
        self.proc = None
        self.llm: subprocess.Popen | None = None
        self.token = ''

    def spawn(self, args, **kw) -> subprocess.Popen:
        proc = subprocess.Popen(args, cwd=root, creationflags=subprocess.CREATE_NO_WINDOW, **kw)
        self.procs.append(proc)
        return proc

    def reset_server(self) -> None:
        """Terminate running llama-server processes so the next request restarts cleanly."""
        from contextlib import ExitStack
        processes, self.procs = self.procs, []
        self.port = self.llm = self.proc = None
        self.token = ''
        with ExitStack() as stack:
            stack.callback(self.slot.release)
            for proc in reversed(processes):
                stack.callback(stop_process, proc, graceful=False)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.reset_server()

    def request(self, route: str, obj=None):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=180)
        try:
            headers = {
                'Authorization': f'Bearer {self.token}',
                'Content-Type': 'application/json',
            }
            conn.request('POST' if obj else 'GET', route, json.dumps(obj) if obj else None, headers)
            response = conn.getresponse()
            data = response.read()
            if response.status != 200:
                raise RuntimeError(str(response.status))
            return json.loads(data)
        finally:
            conn.close()

    def _ensure_server(self, detail, guard) -> None:
        if self.model == 'off':
            raise RuntimeError('本地视觉已关闭')
        if self.port:
            if self.llm and self.llm.poll() is not None:
                raise RuntimeError('llama-server 已退出')
            return
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            self.port = sock.getsockname()[1]
        self.token = secrets.token_hex(24)
        is_9b = self.model == '9B'
        folder = big if is_9b else _resolve_4b_dir()
        gguf = 'Qwen3.5-9B-Q4_K_M.gguf' if is_9b else 'Qwen3.5-4B-Q5_K_M.gguf'
        from asr_policy import cpu_threads
        card = None if self.cpu else vision_device()
        device, layers = placement(self.model, card, self.cpu)
        if device != 'none' and not self.slot.acquire():
            import psutil
            # A busy GPU must not trigger a second, RAM-heavy model on a small PC.
            required = sum((folder / name).stat().st_size for name in (gguf, 'mmproj-F16.gguf'))
            if psutil.virtual_memory().available < required + 1024**3:
                self.device = 'none'
                raise RuntimeError('GPU 暂不可用且内存不足，请稍后重试')
            device, layers = 'none', '0'
        self.device = device
        device_args = ['--device', device, '-ngl', layers, '-t', str(cpu_threads())]
        if device == 'none':
            device_args.append('--no-mmproj-offload')
        args = [
            root / 'engine/llama-server.exe',
            '--host', '127.0.0.1',
            '--port', str(self.port),
            '--api-key', self.token,
            '--no-webui', '--parallel', '1', '--reasoning', 'off', '--no-warmup',
            '-c', '8192',
            *device_args,
            '-m', folder / gguf,
            '--mmproj', folder / 'mmproj-F16.gguf',
        ]
        # Third-party server output can echo prompts and launch arguments.
        self.llm = self.spawn(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              stdin=subprocess.DEVNULL)
        deadline = time.monotonic() + 110
        while True:
            if guard:
                guard()
            if self.llm.poll() is not None or time.monotonic() > deadline:
                raise RuntimeError('llama-server 启动失败')
            try:
                self.request('/health')
                return
            except InterruptedError:
                raise
            except Exception:
                time.sleep(0.4)

    def qwen(self, data: bytes | None, detail=False, guard=None) -> str | None:
        if self.model == 'off' or 'qwen' in self.failed:
            return None
        try:
            stage = '启动'
            try:
                self._ensure_server(detail, guard)
            except InterruptedError:
                raise
            except RuntimeError:
                if self.cpu or getattr(self, 'device', 'none') == 'none':
                    raise
                # Release a failed GPU server before retrying the same model once on CPU.
                self.reset_server()
                if guard:
                    guard()
                self.cpu = True
                self.errors.append('Vulkan 启动失败，改用 CPU')
                self._ensure_server(detail, guard)
            stage = '推理'
            choice = complete(self.request, data, detail, guard)

            if choice.get('finish_reason') == 'length':
                raise ValueError('结构输出达到长度上限，保留整页供核对')
            return choice['message']['content'].strip()
        except InterruptedError:
            self.reset_server()
            raise
        except Exception as exc:
            if not isinstance(exc, ValueError):
                self.reset_server()
            self.failed.add('qwen')
            self.errors.append(f'Qwen: {stage} {failure_reason(exc)}')
            return None
