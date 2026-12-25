"""Work off the UI thread."""

from __future__ import annotations

import traceback

from PySide6.QtCore import QThread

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
