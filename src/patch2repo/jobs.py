"""Work off the UI thread."""

from __future__ import annotations

import traceback
from concurrent.futures import ThreadPoolExecutor

from PySide6.QtCore import QObject, QThread, Signal

from . import cancel


class Job(QThread):
    def __init__(self, work, parent):
        super().__init__(parent)
        self.work = work
        self.value = None
        self.error = None
        self.trace = ""
        self.token = cancel.Token()

    @property
    def abandoned(self) -> bool:
        return self.token.cancelled

    def run(self):
        cancel.current.set(self.token)
        try:
            self.value = self.work()
        except cancel.Cancelled:
            pass
        except Exception as exc:
            self.error = exc
            self.trace = traceback.format_exc()


class Writer(QObject):
    """Saves small things in the order they come, so the window never waits for the disk."""

    ended = Signal(object, object)

    def __init__(self, parent):
        super().__init__(parent)
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="writer")
        self._open = 0
        self.ended.connect(self._ended)

    @property
    def busy(self) -> bool:
        return self._open > 0

    def add(self, work, failed):
        """`failed` gets the error, in the UI thread."""
        self._open += 1

        def run():
            error = None
            try:
                work()
            except Exception as exc:
                error = exc
            self.ended.emit(failed, error)

        try:
            self._pool.submit(run)
        except RuntimeError:
            # the window is closing and the thread is gone
            run()

    def _ended(self, failed, error):
        self._open -= 1
        if error is not None:
            failed(error)

    def settle(self):
        """Wait until everything so far is saved. For work that reads it back."""
        try:
            self._pool.submit(lambda: None).result()
        except RuntimeError:
            return

    def finish(self):
        self._pool.shutdown(wait=True)
