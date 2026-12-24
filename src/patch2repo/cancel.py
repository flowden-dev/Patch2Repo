"""Stops reads whose result nobody needs any more.

A job runs with a token. Cancelling it ends the Git processes the job started and makes
its next `check` raise. Writes never get a cancelled token."""

from __future__ import annotations

import contextlib
import threading
from contextvars import ContextVar


class Cancelled(BaseException):
    """Outside Exception, so handlers for ordinary errors do not swallow it."""


class Token:
    def __init__(self):
        self.cancelled = False
        self._lock = threading.Lock()
        self._processes = set()

    def cancel(self):
        with self._lock:
            self.cancelled = True
            for process in self._processes:
                with contextlib.suppress(OSError):
                    process.kill()

    @contextlib.contextmanager
    def watch(self, process):
        with self._lock:
            self._processes.add(process)
            if self.cancelled:
                with contextlib.suppress(OSError):
                    process.kill()
        try:
            yield
        finally:
            with self._lock:
                self._processes.discard(process)


current: ContextVar[Token | None] = ContextVar("patch2repo_cancel", default=None)


def check():
    token = current.get()
    if token is not None and token.cancelled:
        raise Cancelled


def watch(process):
    token = current.get()
    return token.watch(process) if token is not None else contextlib.nullcontext()
