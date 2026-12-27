"""Idle-expiring QA server, serialized across Windows clients of this data directory."""
import atexit
import threading
import time
import sys
from dbcore import BACKGROUND
from contextlib import contextmanager

import localvision

_IDLE_SECONDS = 12
_lease = None


def _claim():
    """One QA server per Windows data directory. Closing the handle releases the lock."""
    global _lease
    if sys.platform != 'win32':
        return
    import errno
    import msvcrt
    f = (BACKGROUND / 'qa-server.lock').open('a+b')
    deadline = time.monotonic() + 120
    try:
        while True:
            f.seek(0)
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                _lease = f
                return
            except OSError as e:
                if e.errno not in (errno.EACCES, errno.EAGAIN):
                    raise
                if time.monotonic() >= deadline:
                    raise TimeoutError("视觉服务仍在使用中") from e
                time.sleep(0.25)
    except BaseException:
        f.close()
        raise


_lock = threading.Lock()
_batch = _timer = None


def _reset():
    global _batch, _timer, _lease
    if _timer:
        _timer.cancel()
        _timer = None
    try:
        if _batch:
            _batch.reset_server()
    finally:
        _batch = None
        if _lease is not None:
            _lease.close()
            _lease = None


def shutdown():
    with _lock:
        _reset()


def _expire():
    with _lock:
        if _timer is threading.current_thread():
            _reset()


@contextmanager
def session():
    global _batch, _timer
    with _lock:
        selected = localvision.qa_model()
        if _batch and (_batch.model != selected or
                       (_batch.llm and _batch.llm.poll() is not None)):
            _reset()
        if selected == 'off':
            yield None
            return
        if _timer:
            _timer.cancel()
        try:
            if _batch is None:
                try:
                    _claim()
                except TimeoutError:
                    # Keep text hits and use the existing unavailable-vision warning.
                    yield None
                    return
                _batch = localvision.Batch(model=selected)
            yield _batch
        except BaseException:
            _reset()
            raise
        if not _batch.llm:
            _reset()
        else:
            _timer = threading.Timer(_IDLE_SECONDS, _expire)
            _timer.daemon = True
            _timer.start()


atexit.register(shutdown)
