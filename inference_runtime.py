"""Shared lifetime rules for private inference subprocesses."""
from __future__ import annotations

from contextlib import contextmanager, suppress
import subprocess
import threading


def stop_process(proc, *, graceful=True):
    """Close a pipe worker with EOF, or terminate a loopback server immediately."""
    if proc is None:
        return
    try:
        if graceful and proc.stdin:
            with suppress(OSError):
                proc.stdin.close()
        if not graceful and proc.poll() is None:
            proc.kill()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
    finally:
        for stream in (proc.stdout, proc.stdin):
            if stream and not stream.closed:
                with suppress(OSError):
                    stream.close()


@contextmanager
def request_deadline(proc, seconds):
    """A watchdog belongs to exactly one request, including on reused workers."""
    expired = threading.Event()

    def expire():
        expired.set()
        with suppress(OSError):
            proc.kill()

    timer = threading.Timer(seconds, expire)
    timer.daemon = True
    timer.start()
    try:
        try:
            yield
        finally:
            timer.cancel()
            timer.join()
    except InterruptedError:
        raise
    except (OSError, ValueError, RuntimeError) as exc:
        if expired.is_set():
            raise TimeoutError('推理子进程响应超时') from exc
        raise
    if expired.is_set():
        raise TimeoutError('推理子进程响应超时')
