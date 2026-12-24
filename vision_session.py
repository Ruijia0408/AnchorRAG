"""A single serialized, idle-expiring QA server per MCP process."""
import atexit
import threading
from contextlib import contextmanager

import localvision

_lock = threading.Lock()
_batch = _timer = None


def _reset():
    global _batch, _timer
    if _timer:
        _timer.cancel()
        _timer = None
    if _batch:
        _batch.reset_server()
        _batch = None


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
        if _batch is None:
            _batch = localvision.Batch(model=selected)
        try:
            yield _batch
        except BaseException:
            _reset()
            raise
        if not _batch.llm:
            _reset()
        else:
            _timer = threading.Timer(45, _expire)
            _timer.daemon = True
            _timer.start()


atexit.register(shutdown)
