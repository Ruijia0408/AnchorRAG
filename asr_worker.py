"""Persistent local ASR worker. Only PCM and JSON cross the pipe."""
import ctypes
import json
import os
import re
import struct
import sys
import time
from functools import lru_cache

from dbcore import BACKGROUND, MODELS, ROOT, read_json

MAX_NEW = 220


@lru_cache(maxsize=2)
def tokenizer(folder):
    # Legacy ASR environments have their own NumPy and sherpa, but no tokenizer.
    sys.path.append(str(ROOT / 'packages'))
    from tokenizers import ByteLevelBPETokenizer
    return ByteLevelBPETokenizer(str(folder / 'vocab.json'), str(folder / 'merges.txt'))


def failure(text, folder=None):
    if not text.strip() or '$LANG' in text or '<|im_' in text:
        return '空白或异常标记'
    if re.search(r'(.{2,28})\1{4,}', text):
        return '重复或疑似截断'
    if len(text.encode('utf-8')) >= MAX_NEW - 5:
        try:
            count = len(tokenizer(folder).encode(text))
        except (ImportError, OSError, ValueError, TypeError, RuntimeError):
            # Conservative fallback when the optional tokenizer is unavailable.
            count = len(re.findall(r'[^\x00-\x7f]|[a-zA-Z]{1,5}|\d{1,3}|[^\w\s]', text))
        if count >= MAX_NEW - 5:
            return '重复或疑似截断'
    return ''


def transcribe(x, decode, folder):
    if not len(x):
        return ['', '', '音轨无数据', []]
    if max(abs(x.min()), abs(x.max())) < 0.0001:
        return ['', '', '', []]
    text = decode(x)
    flag = failure(text, folder)
    if flag and len(x) > 64000:
        mid = len(x) // 2
        halves = [decode(x[:mid]), decode(x[mid:])]
        if not any(failure(part, folder) for part in halves):
            return [text, ' '.join(halves), '分段重试，请留意衔接', halves]
        return [text, text, flag, halves]
    return [text, text, flag, []]


def efficiency_mode():
    # This process is dedicated to CPU ASR. Never throttle the manager or GPU host.
    if os.name != 'nt':
        return False
    from ctypes import wintypes
    try:
        kernel = ctypes.WinDLL('kernel32')
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        setter = kernel.SetProcessInformation
        setter.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        setter.restype = wintypes.BOOL
        # ProcessPowerThrottling, version 1, EXECUTION_SPEED control/state.
        state = (wintypes.DWORD * 3)(1, 1, 1)
        return bool(setter(kernel.GetCurrentProcess(), 4, ctypes.byref(state), ctypes.sizeof(state)))
    except (AttributeError, OSError):
        return False


def main():
    import numpy as np
    import asr_runtime
    asr_runtime.activate()
    import sherpa_onnx

    cfg = read_json(BACKGROUND / 'asr.json', {'model': '0.6B', 'threads': 4})
    p = next(MODELS.glob('sherpa-onnx-qwen3-asr-' + cfg['model'] + '-int8*'))
    provider = os.environ.get('ANCHORRAG_WORKER_DEVICE', 'cpu')
    threads = int(os.environ.get('ANCHORRAG_WORKER_THREADS', cfg.get('threads', 4)))
    eco = provider == 'cpu' and efficiency_mode()
    rec = sherpa_onnx.OfflineRecognizer.from_qwen3_asr(
        conv_frontend=str(p / 'conv_frontend.onnx'), encoder=str(p / 'encoder.int8.onnx'),
        decoder=str(p / 'decoder.int8.onnx'), tokenizer=str(p / 'tokenizer'),
        num_threads=threads, provider=provider, max_total_len=512, max_new_tokens=MAX_NEW)

    def decode(x):
        stream = rec.create_stream()
        stream.accept_waveform(16000, x)
        rec.decode_stream(stream)
        return stream.result.text

    while header := sys.stdin.buffer.read(4):
        n = struct.unpack('<I', header)[0]
        if n > 16000 * 4 * 26:
            raise ValueError('PCM length')
        raw = sys.stdin.buffer.read(n)
        if len(raw) != n:
            break
        started = time.monotonic()
        result = transcribe(np.frombuffer(raw, dtype='<f4'), decode, p / 'tokenizer')
        if os.environ.get('ANCHORRAG_WORKER_PROTOCOL') == '2':
            if provider == 'cuda':
                ctypes.windll.kernel32.GetModuleHandleW.restype = ctypes.c_void_p
            loaded = provider == 'cuda' and bool(
                ctypes.windll.kernel32.GetModuleHandleW('onnxruntime_providers_cuda.dll'))
            result = dict(result=result, elapsed=time.monotonic() - started, cuda=loaded, eco=eco)
        print(json.dumps(result), flush=True)


if __name__ == '__main__':
    main()
