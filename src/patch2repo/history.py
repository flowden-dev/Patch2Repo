"""A searchable list of applied patches and what became of them."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

from . import cancel, icons
from .components import SearchField, icon_label, mono
from .desktop import reveal
from .engine import read_recovery
from .jobs import Job
from .overview import counts_html
from .patch import Patch, PatchError
from .storage import HistoryEntry
from .theme import C

COLUMNS = ("When", "Patch", "Repository", "Commit")
SEARCHED = 40
SHOWN = 1000


def when_text(moment: float, now: datetime | None = None) -> str:
    """Today and yesterday by name, older days with their date."""
    now = now or datetime.now()
    then = datetime.fromtimestamp(moment)
    clock = f"{then:%H:%M}"
    if then.date() == now.date():
        return f"Today {clock}"
    if then.date() == (now - timedelta(days=1)).date():
        return f"Yesterday {clock}"
    return f"{then:%Y-%m-%d} {clock}"


def fate(entry: HistoryEntry) -> tuple[str, str, str]:
    """(icon, tone, words) for what happened after the apply."""
    if entry.undone:
        return "undo", "dim", "Undone"
    if entry.pushed:
        return "upload", "ok", "Committed and pushed"
    if entry.commit_id:
        return "commit", "signal", "Committed"
    return "bolt", "warn", "Applied, no commit found"


class HistoryDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.host = window
        self.entries: list[HistoryEntry] = []
        self._job: Job | None = None
        self.setWindowTitle("History")
        self.resize(1080, 620)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)
        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(icon_label("history", "signal", 22))
        title = QLabel("History")
        title.setObjectName("bigTitle")
        head.addWidget(title)
        self.count = QLabel()
        self.count.setObjectName("count")
        head.addWidget(self.count)
        head.addSpacing(14)
        self.search = SearchField("search", "Patch, repository, commit or file")
        self.search.textChanged.connect(self._filter)
        head.addWidget(self.search, 1)
        layout.addLayout(head)
        self.list = QTreeWidget()
        self.list.setHeaderLabels(COLUMNS)
        self.list.setRootIsDecorated(False)
        self.list.setUniformRowHeights(True)
        self.list.setIconSize(QSize(15, 15))
        self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        header = self.list.header()
        header.setStretchLastSection(False)
        for column, mode in enumerate(
            (
                QHeaderView.ResizeMode.ResizeToContents,
                QHeaderView.ResizeMode.Stretch,
                QHeaderView.ResizeMode.ResizeToContents,
                QHeaderView.ResizeMode.Stretch,
            )
        ):
            header.setSectionResizeMode(column, mode)
        self.list.currentItemChanged.connect(self._selected)
        self.list.itemDoubleClicked.connect(lambda *_: self._open())
        layout.addWidget(self.list, 1)
        self.detail = QLabel()
        self.detail.setObjectName("dim")
        self.detail.setTextFormat(Qt.TextFormat.RichText)
        self.detail.setWordWrap(True)
        self.detail.setMinimumHeight(38)
        self.detail.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.detail)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.undo_button = self._button(
            "undo", "Undo", "Put back the files from before", self._undo
        )
        self.open_button = self._button("patch", "Open patch", "Open the patch again", self._open)
        self.commit_button = self._button("copy", "Commit ID", "Copy the commit ID", self._copy)
        self.folder_button = self._button(
            "folder", "Repository", "Open the repository folder", self._folder
        )
        self.backup_button = self._button(
            "lifebuoy", "Recovery copy", "Show the ZIP with the original files", self._backup
        )
        self.buttons = (
            self.undo_button,
            self.open_button,
            self.commit_button,
            self.folder_button,
            self.backup_button,
        )
        for button in self.buttons:
            row.addWidget(button)
        row.addStretch()
        close = QPushButton(icons.icon("x"), " Close")
        close.clicked.connect(self.reject)
        row.addWidget(close)
        layout.addLayout(row)
        self.load()
        self.search.setFocus()

    def _button(self, icon_name, text, tip, slot) -> QPushButton:
        button = QPushButton(icons.icon(icon_name), f" {text}")
        button.setToolTip(tip)
        button.setAutoDefault(False)
        button.clicked.connect(slot)
        return button

    # entries

    def load(self, selected: int = 0):
        try:
            self.entries = self.host.store.history()
        except Exception as exc:
            logging.getLogger("patch2repo").warning("History: %s", exc)
            self.entries = []
            self.detail.setText("The history could not be read.")
        self._filter(selected=selected)
        self._search_commits()

    def _filter(self, *_, selected: int = 0):
        words = self.search.text().casefold().split()
        found = [e for e in self.entries if e.matches(words)] if words else self.entries
        keep = selected or (self.current().id if self.current() else 0)
        self.list.blockSignals(True)
        self.list.clear()
        chosen = None
        for entry in found[:SHOWN]:
            item = self._item(entry)
            self.list.addTopLevelItem(item)
            if entry.id == keep:
                chosen = item
        self.list.blockSignals(False)
        self.count.setText(str(len(found)) if not words else f"{len(found)} of {len(self.entries)}")
        self.list.setCurrentItem(chosen or self.list.topLevelItem(0))
        self._selected()

    def _item(self, entry: HistoryEntry) -> QTreeWidgetItem:
        icon, tone, words = fate(entry)
        name = Path(entry.repository).name or entry.repository
        commit = f"{entry.commit_id[:7]}  {entry.subject}" if entry.commit_id else words
        item = QTreeWidgetItem([when_text(entry.applied), entry.title or entry.patch, name, commit])
        item.setData(0, Qt.ItemDataRole.UserRole, entry)
        item.setIcon(0, icons.icon(icon, tone))
        item.setToolTip(0, words)
        item.setToolTip(1, entry.patch)
        item.setToolTip(2, entry.repository + (f"\n{entry.branch}" if entry.branch else ""))
        item.setToolTip(3, entry.commit_id)
        for column, color in ((0, C.DIM), (2, C.TEXT), (3, C.DIM)):
            item.setForeground(column, QColor(color))
        item.setFont(2, mono(9))
        item.setFont(3, mono(8.75))
        item.setSizeHint(0, QSize(178, 30))
        if entry.undone:
            for column in range(len(COLUMNS)):
                item.setForeground(column, QColor(C.FAINT))
        return item

    def current(self) -> HistoryEntry | None:
        item = self.list.currentItem()
        return item.data(0, Qt.ItemDataRole.UserRole) if item else None

    def _selected(self, *_):
        entry = self.current()
        for button in self.buttons:
            button.setEnabled(entry is not None)
        if entry is None:
            self.detail.setText(
                "No patch matches this search." if self.entries else "No patch was applied yet."
            )
            return
        backup = bool(entry.backup) and Path(entry.backup).is_file()
        exists = Path(entry.repository).is_dir()
        self.undo_button.setEnabled(backup and exists and not entry.undone and not entry.commit_id)
        self.open_button.setEnabled(backup)
        self.backup_button.setEnabled(backup)
        self.commit_button.setEnabled(bool(entry.commit_id))
        self.folder_button.setEnabled(exists)
        files = ", ".join(_escape(path) for path in entry.files[:6])
        if len(entry.files) > 6:
            files += f" and {len(entry.files) - 6} more"
        branch = f" on {_escape(entry.branch)}" if entry.branch else ""
        self.detail.setText(
            f'<span style="color:{C.TEXT}">{_escape(entry.patch)}</span>{branch}&nbsp;&nbsp; '
            f"{counts_html(entry.removed, entry.added)}<br>"
            f'<span style="color:{C.FAINT}">{files}</span>'
        )

    # commits made in other programs

    def _search_commits(self):
        """Patches applied here may have been committed in Visual Studio later."""
        engine = self.host.engine
        if engine is None or self._job is not None:
            return
        due = [
            e
            for e in self.entries[:SEARCHED]
            if not e.undone and not (e.commit_id and e.pushed) and Path(e.repository).is_dir()
        ]
        if not due:
            return
        store = self.host.store

        def work():
            changed = 0
            for entry in due:
                cancel.check()
                root = Path(entry.repository)
                try:
                    commit = entry.commit_id
                    if not commit:
                        patch = Patch.parse(read_recovery(Path(entry.backup)).patch, entry.patch)
                        found = engine.find_commit(root, patch, entry.applied)
                        if found is None:
                            continue
                        commit = found.oid
                        store.update_history(entry.id, commit_id=commit, subject=found.subject)
                        changed += 1
                    if engine.is_pushed(root, commit):
                        store.update_history(entry.id, pushed=1)
                        changed += 1
                except (PatchError, OSError) as exc:
                    logging.getLogger("patch2repo").info("History: %s", exc)
            return changed

        job = Job(work, self)
        self._job = job

        def finished():
            if job.abandoned:
                return
            self._job = None
            if job.error is None and job.value:
                entry = self.current()
                self.entries = store.history()
                self._filter(selected=entry.id if entry else 0)

        job.finished.connect(finished)
        job.start()

    def done(self, result):
        if self._job is not None:
            self._job.token.cancel()
            self._job.wait()
            self._job = None
        super().done(result)

    # actions

    def _undo(self):
        entry = self.current()
        if entry is not None:

            def finished(problem: str):
                self.load(entry.id)
                if problem:
                    self.detail.setText(f'<span style="color:{C.AMBER}">{_escape(problem)}</span>')

            self.host.undo_entry(entry, finished)

    def _open(self):
        entry = self.current()
        if entry is None or not self.open_button.isEnabled():
            return
        problem = self.host.open_entry(entry)
        if problem:
            self.detail.setText(f'<span style="color:{C.AMBER}">{_escape(problem)}</span>')
        else:
            self.accept()

    def _copy(self):
        entry = self.current()
        if entry is not None and entry.commit_id:
            QApplication.clipboard().setText(entry.commit_id)
            self.detail.setText(f"Copied {entry.commit_id}")

    def _folder(self):
        entry = self.current()
        if entry is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(entry.repository))

    def _backup(self):
        entry = self.current()
        if entry is not None:
            reveal(Path(entry.backup))


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
