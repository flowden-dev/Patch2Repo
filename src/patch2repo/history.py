"""A searchable list of applied patches and what became of them."""

from __future__ import annotations

import logging
import zipfile
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import cancel, icons
from .components import FileList, FileRow, SearchField, icon_label, mono
from .desktop import reveal
from .engine import read_recovery
from .jobs import Job
from .overview import counts_html
from .patch import Patch, PatchError
from .storage import HistoryEntry
from .theme import C

COLUMNS = ("When", "Patch", "Repository", "Commit")
SEARCHED = 200
SHOWN = 1000
SIZE = QSize(1180, 780)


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


def fate(entry: HistoryEntry, searched: bool = True) -> tuple[str, str, str]:
    """(icon, tone, words) for what happened after the apply."""
    if entry.undone:
        return "undo", "dim", "Undone"
    if entry.pushed:
        return "upload", "ok", "Committed and pushed"
    if entry.commit_id:
        return "commit", "signal", "Committed"
    return "bolt", "warn", "Applied, no commit found" if searched else "Applied"


@dataclass(frozen=True)
class Look:
    """What the disk says about an entry."""

    backup: bool
    repository: bool
    files: tuple[FileRow, ...]


def look_at(entry: HistoryEntry) -> Look:
    """Reads the recovery copy for the change in every file. Without it only the paths are known."""
    backup = Path(entry.backup)
    files = tuple(FileRow(path) for path in entry.files)
    kept = bool(entry.backup) and backup.is_file()
    if kept:
        try:
            with zipfile.ZipFile(backup) as archive:
                patch = Patch.parse(archive.read("reviewed.patch"), entry.patch)
            files = tuple(
                FileRow(c.path, c.kind, None if c.binary else (c.removed, c.added), c.binary)
                for c in patch.files
            )
        except (OSError, KeyError, ValueError, PatchError, zipfile.BadZipFile) as exc:
            logging.getLogger("patch2repo").info("Files of %s: %s", backup.name, exc)
    return Look(kept, Path(entry.repository).is_dir(), files)


class HistoryDialog(QDialog):
    """Opens at once. Everything that needs the disk or Git comes in from background jobs."""

    commit_found = Signal(object)

    def __init__(self, window):
        super().__init__(window)
        self.host = window
        self.entries: list[HistoryEntry] = []
        self._items: dict[int, QTreeWidgetItem] = {}
        self._looks: dict[int, Look] = {}
        self._job: Job | None = None
        self._look_job: Job | None = None
        self._searched = False
        # only the newest entries are looked up in their repositories
        self._near: set[int] = set()
        self.setWindowTitle("History")
        self.setMinimumSize(760, 480)
        self.commit_found.connect(self._update_entry)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(12)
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
        self.search = SearchField("search", "Search for patch, repository, commit or file")
        self.search.textChanged.connect(self._filter)
        head.addWidget(self.search, 1)
        layout.addLayout(head)
        self.parts = QSplitter(Qt.Orientation.Vertical)
        self.parts.setChildrenCollapsible(False)
        self.parts.setHandleWidth(9)
        self.parts.setObjectName("gap")
        self.parts.addWidget(self._build_list())
        self.parts.addWidget(self._build_detail())
        self.parts.setStretchFactor(0, 3)
        self.parts.setStretchFactor(1, 2)
        layout.addWidget(self.parts, 1)
        foot = QHBoxLayout()
        foot.setSpacing(12)
        foot.addWidget(
            self._button(
                "lifebuoy",
                "Recovery folder",
                "Open the folder with all recovery copies",
                window.open_backups,
            )
        )
        self.note = QLabel()
        self.note.setObjectName("dim")
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setWordWrap(True)
        foot.addWidget(self.note, 1)
        close = QPushButton(icons.icon("x"), " Close")
        close.setAutoDefault(False)
        close.clicked.connect(self.reject)
        foot.addWidget(close)
        layout.addLayout(foot)
        # keeps the buttons as they are while the next entry is looked up in a moment
        self._late = QTimer(self)
        self._late.setSingleShot(True)
        self._late.setInterval(150)
        self._late.timeout.connect(self._show_look)
        saved = window.place("history", 3)
        self.resize(QSize(*saved[:2]) if saved else SIZE)
        self._lower = saved[2] if saved else 0
        self._selected()
        self.load()
        self.search.setFocus()

    def showEvent(self, event):
        super().showEvent(event)
        if event.spontaneous():
            return
        # the real height is only known now
        room = self.parts.height() - self.parts.handleWidth()
        lower = self._lower or room * 40 // 100
        self.parts.setSizes([room - lower, lower])

    def _build_list(self) -> QTreeWidget:
        self.list = QTreeWidget()
        self.list.setHeaderLabels(COLUMNS)
        self.list.setRootIsDecorated(False)
        self.list.setUniformRowHeights(True)
        self.list.setIconSize(QSize(15, 15))
        self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.list.setMinimumHeight(140)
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
        return self.list

    def _build_detail(self) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 4, 0, 0)
        column.setSpacing(10)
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
        column.addLayout(row)
        self.detail = QLabel()
        self.detail.setObjectName("patchLine")
        self.detail.setTextFormat(Qt.TextFormat.RichText)
        self.detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        column.addWidget(self.detail)
        self.files = FileList()
        column.addWidget(self.files, 1)
        page.setMinimumHeight(170)
        return page

    def _button(self, icon_name, text, tip, slot) -> QPushButton:
        button = QPushButton(icons.icon(icon_name), f" {text}")
        button.setToolTip(tip)
        button.setAutoDefault(False)
        button.clicked.connect(slot)
        return button

    # background work

    def busy(self) -> bool:
        return self._job is not None or self._look_job is not None

    def _start(self, name: str, work, done):
        """Run one job per name. A newer one replaces it."""
        self._stop(name)
        job = Job(work, self.host)
        setattr(self, name, job)

        def finished():
            if job.abandoned:
                return
            setattr(self, name, None)
            job.deleteLater()
            if job.error is not None:
                logging.getLogger("patch2repo").warning("History: %s\n%s", job.error, job.trace)
            done(job.value, job.error)

        job.finished.connect(finished)
        job.start()

    def _stop(self, name: str):
        job = getattr(self, name)
        if job is not None:
            setattr(self, name, None)
            job.token.cancel()
            self.host.retire(job)

    def load(self, selected: int = 0):
        store, writer = self.host.store, self.host.writer

        def work():
            writer.settle()
            return store.history(), store.backups_imported()

        def done(found, error):
            if error is not None:
                self.note.setText("History not readable")
                return
            self.entries, complete = found
            self._near = {entry.id for entry in self.entries[:SEARCHED]}
            self._looks.clear()
            self._filter(selected=selected)
            if complete:
                self._search_commits()
            else:
                self._import()

        self._start("_job", work, done)

    def _import(self):
        """Earlier versions had no history, but their recovery copies tell the same."""
        self.note.setText("Reading the recovery copies of earlier versions…")

        def done(count, error):
            self.note.clear()
            if count:
                entry = self.current()
                self.load(entry.id if entry else 0)
            else:
                self._search_commits()

        self._start("_job", self.host.store.import_backups, done)

    # entries

    def _filter(self, *_, selected: int = 0):
        words = self.search.text().casefold().split()
        found = [e for e in self.entries if e.matches(words)] if words else self.entries
        keep = selected or (self.current().id if self.current() else 0)
        self.list.blockSignals(True)
        self.list.clear()
        self._items = {entry.id: self._item(entry) for entry in found[:SHOWN]}
        self.list.addTopLevelItems(list(self._items.values()))
        self.list.blockSignals(False)
        self.count.setText(str(len(found)) if not words else f"{len(found)} of {len(self.entries)}")
        self.list.setCurrentItem(self._items.get(keep) or self.list.topLevelItem(0))
        self._selected()

    def _item(self, entry: HistoryEntry) -> QTreeWidgetItem:
        item = QTreeWidgetItem()
        item.setFont(2, mono(9))
        item.setFont(3, mono(8.75))
        item.setSizeHint(0, QSize(178, 30))
        self._fill_item(item, entry)
        return item

    def _fill_item(self, item: QTreeWidgetItem, entry: HistoryEntry):
        icon, tone, words = fate(entry, entry.id in self._near)
        name = Path(entry.repository).name or entry.repository
        commit = f"{entry.commit_id[:7]}  {entry.subject}" if entry.commit_id else words
        texts = (when_text(entry.applied), entry.title or entry.patch, name, commit)
        for column, text in enumerate(texts):
            item.setText(column, text)
        item.setData(0, Qt.ItemDataRole.UserRole, entry)
        item.setIcon(0, icons.icon(icon, tone))
        item.setToolTip(0, words)
        item.setToolTip(1, entry.patch)
        item.setToolTip(2, entry.repository + (f"\n{entry.branch}" if entry.branch else ""))
        item.setToolTip(3, entry.commit_id)
        for column, color in ((0, C.DIM), (1, C.TEXT), (2, C.TEXT), (3, C.DIM)):
            item.setForeground(column, QColor(C.FAINT if entry.undone else color))

    def _update_entry(self, entry: HistoryEntry):
        """A commit was found for an entry on screen."""
        self.entries = [entry if e.id == entry.id else e for e in self.entries]
        item = self._items.get(entry.id)
        if item is not None:
            self._fill_item(item, entry)
            if item is self.list.currentItem():
                self._show_look()

    def current(self) -> HistoryEntry | None:
        item = self.list.currentItem()
        return item.data(0, Qt.ItemDataRole.UserRole) if item else None

    def _selected(self, *_):
        entry = self.current()
        self.note.clear()
        if entry is None or entry.id in self._looks:
            self._stop("_look_job")
            self._late.stop()
            self._show_look()
            return

        def done(look, error):
            if look is not None:
                self._looks[entry.id] = look
            self._late.stop()
            self._show_look()

        self._late.start()
        self._start("_look_job", lambda: look_at(entry), done)

    def _show_look(self):
        entry = self.current()
        if entry is None:
            for button in self.buttons:
                button.setEnabled(False)
            self.files.show_rows(())
            self.detail.setText(
                ""
                if self._job is not None
                else "No patch matches this search."
                if self.entries
                else "No patch was applied yet."
            )
            return
        look = self._looks.get(entry.id) or Look(
            False, False, tuple(FileRow(path) for path in entry.files)
        )
        self.undo_button.setEnabled(
            look.backup and look.repository and not entry.undone and not entry.commit_id
        )
        self.open_button.setEnabled(look.backup)
        self.backup_button.setEnabled(look.backup)
        self.commit_button.setEnabled(bool(entry.commit_id))
        self.folder_button.setEnabled(look.repository)
        files = "1 file" if len(look.files) == 1 else f"{len(look.files):,} files"
        branch = f" on {_escape(entry.branch)}" if entry.branch else ""
        self.detail.setText(
            f'<span style="color:{C.TEXT}; font-weight:600">{_escape(entry.patch)}</span>'
            f"{branch}&nbsp;&nbsp;&nbsp; {files}&nbsp;&nbsp;&nbsp; "
            f"{counts_html(entry.removed, entry.added)}"
        )
        self.files.show_rows(look.files)

    # commits made in other programs

    def _search_commits(self):
        """Patches applied here may have been committed in Visual Studio later."""
        engine = self.host.engine
        if engine is None or self._searched:
            return
        self._searched = True
        due = [
            e
            for e in self.entries
            if e.id in self._near and not e.undone and not (e.commit_id and e.pushed)
        ]
        if not due:
            return
        store, found_one = self.host.store, self.commit_found
        there: dict[str, bool] = {}

        def work():
            for entry in due:
                cancel.check()
                root = Path(entry.repository)
                if entry.repository not in there:
                    there[entry.repository] = root.is_dir()
                if not there[entry.repository]:
                    continue
                try:
                    now = entry
                    if not now.commit_id:
                        patch = Patch.parse(read_recovery(Path(entry.backup)).patch, entry.patch)
                        found = engine.find_commit(root, patch, entry.applied)
                        if found is None:
                            continue
                        now = replace(now, commit_id=found.oid, subject=found.subject)
                        store.update_history(entry.id, commit_id=found.oid, subject=found.subject)
                    if engine.is_pushed(root, now.commit_id):
                        now = replace(now, pushed=True)
                        store.update_history(entry.id, pushed=1)
                    if now != entry:
                        cancel.check()
                        found_one.emit(now)
                except (PatchError, OSError) as exc:
                    logging.getLogger("patch2repo").info("History: %s", exc)

        self._start("_job", work, lambda *_: None)

    def done(self, result):
        # the jobs end in the background, so the window closes at once
        self._stop("_job")
        self._stop("_look_job")
        self._late.stop()
        self.host.keep_place("history", [self.width(), self.height(), self.parts.sizes()[1]])
        super().done(result)

    # actions

    def _problem(self, text: str):
        self.note.setText(text)

    def _undo(self):
        entry = self.current()
        if entry is not None:

            def finished(problem: str):
                self.load(entry.id)
                if problem:
                    self._problem(problem)

            self.host.undo_entry(entry, finished)

    def _open(self):
        entry = self.current()
        if entry is None or not self.open_button.isEnabled():
            return
        problem = self.host.open_entry(entry)
        if problem:
            self._problem(problem)
        else:
            self.accept()

    def _copy(self):
        entry = self.current()
        if entry is not None and entry.commit_id:
            QApplication.clipboard().setText(entry.commit_id)
            self.note.setText(f"Copied {entry.commit_id}")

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
