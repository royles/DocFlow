"""Stopping a question the person no longer wants answered.

The browser names each question with an id. Stopping that id makes the work give up at its next check, and stops waiting on a model
or a query that is still running (the model call finishes in the background and its answer is dropped).
"""

import contextvars
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import contextmanager

from backend import security
from backend.errors import BadRequest

POLL_SECONDS = 0.2
EARLY_SECONDS = 120


class Stopped(BadRequest):
    pass


_lock = threading.Lock()
_active: dict[str, tuple[threading.Event, str]] = {}
_early: dict[str, tuple[float, str]] = {}
_current: contextvars.ContextVar[threading.Event | None] = contextvars.ContextVar("stopping", default=None)
_pool = ThreadPoolExecutor(max_workers=16, thread_name_prefix="stoppable")


@contextmanager
def watch(request_id: str):
    """Make the work inside stoppable under `request_id`."""
    request_id = str(request_id or "")[:80]
    if not request_id:
        yield
        return
    event = threading.Event()
    owner = security.current_user()
    with _lock:
        cutoff = time.time() - EARLY_SECONDS
        for key in [key for key, (at, _) in _early.items() if at < cutoff]:
            del _early[key]
        early = _early.pop(request_id, None)
        if early and early[1] == owner:
            event.set()
        _active[request_id] = (event, owner)
    token = _current.set(event)
    try:
        yield
    finally:
        _current.reset(token)
        with _lock:
            _active.pop(request_id, None)


def stop(request_id: str) -> dict:
    request_id = str(request_id or "")[:80]
    user = security.current_user()
    with _lock:
        found = _active.get(request_id)
        if found is None:
            _early[request_id] = (time.time(), user)
            return {"stopped": False}
        event, owner = found
        if owner != user and not security.is_admin():
            return {"stopped": False}
        event.set()
    return {"stopped": True}


def check() -> None:
    event = _current.get()
    if event is not None and event.is_set():
        raise Stopped("Stopped.")


def wait(future, timeout: float | None = None):
    """future.result(timeout), giving up as soon as the question is stopped."""
    event = _current.get()
    if event is None:
        return future.result(timeout=timeout)
    deadline = None if not timeout else time.monotonic() + timeout
    while True:
        if event.is_set():
            raise Stopped("Stopped.")
        step = POLL_SECONDS if deadline is None else max(0.0, min(POLL_SECONDS, deadline - time.monotonic()))
        try:
            return future.result(timeout=step)
        except FutureTimeout:
            if deadline is not None and time.monotonic() >= deadline:
                raise


def run(func, *args, **kwargs):
    """Call func, giving up on it as soon as the question is stopped."""
    if _current.get() is None:
        return func(*args, **kwargs)
    check()
    context = contextvars.copy_context()
    return wait(_pool.submit(context.run, func, *args, **kwargs))
