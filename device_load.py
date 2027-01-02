"""Read-only utilization probe shared by task preparation and the idle worker."""
import os
from pathlib import Path
import subprocess


def gpu() -> tuple[int, int]:
    try:
        smi = Path(os.environ['SystemRoot']) / 'System32/nvidia-smi.exe'
        out = subprocess.check_output(
            [str(smi), '--query-gpu=utilization.gpu,memory.free', '--format=csv,noheader,nounits'],
            timeout=6, creationflags=subprocess.CREATE_NO_WINDOW, stderr=subprocess.DEVNULL,
        )
        values = [[int(n.strip()) for n in line.split(b',')] for line in out.splitlines() if line.strip()]
        return max(v[0] for v in values), min(v[1] for v in values)
    except Exception:
        try:
            from asr_vulkan import windows_load
            return windows_load()
        except Exception:
            return 101, 0
