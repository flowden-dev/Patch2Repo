"""The History window opens at once and fills up in the background."""

import json
import threading
import time
import zipfile

import pytest
from conftest import run
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from test_finish import applied
from test_review_workflow import two_file_patch, wait_idle
from test_ui import make_window, ready

from patch2repo.components import FileRow
from patch2repo.history import SEARCHED, HistoryDialog, fate
from patch2repo.storage import HistoryEntry, Store


@pytest.fixture
def window(qtbot, tmp_path, repo):
    window = make_window(qtbot, tmp_path, repo, two_file_patch(repo))
    ready(qtbot, window)
    wait_idle(qtbot, window)
    return window


def open_history(qtbot, window) -> HistoryDialog:
    dialog = HistoryDialog(window)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: not dialog.busy(), timeout=10000)
    return dialog


def add(store, count, **values):
    now = time.time()
    for n in range(count):
        store.add_history(
            HistoryEntry(
                now - 60 * n, f"{n:03}.patch", "/none", files=("src/a.cpp", "b.py"), **values
            )
        )


def test_the_window_does_not_wait_for_the_disk(qtbot, window, monkeypatch):
    add(window.store, 3)
    release, real = threading.Event(), Store.history

    def slow(self):
        release.wait(20)
        return real(self)

    monkeypatch.setattr(Store, "history", slow)
    dialog = HistoryDialog(window)
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.isVisible()
    assert dialog.list.topLevelItemCount() == 0
    release.set()
    qtbot.waitUntil(lambda: dialog.list.topLevelItemCount() == 3, timeout=10000)


def test_closing_does_not_wait_for_a_running_read(qtbot, window, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(Store, "history", lambda self: release.wait(20) and [])
    dialog = HistoryDialog(window)
    dialog.show()
    started = time.monotonic()
    dialog.reject()
    dialog.deleteLater()
    assert time.monotonic() - started < 2
    assert window._retired
    release.set()
    qtbot.waitUntil(lambda: not window._retired, timeout=10000)


def test_buttons_are_above_the_patch_and_its_files(qtbot, window):
    applied(qtbot, window, window.current_tab())
    dialog = open_history(qtbot, window)
    assert dialog.search.placeholderText() == "Search for patch, repository, commit or file"

    def top(widget):
        return widget.mapTo(dialog, widget.rect().topLeft()).y()

    for button in dialog.buttons:
        assert top(dialog.list) < top(button) < top(dialog.detail) < top(dialog.files)
    assert "sample.patch" in dialog.detail.text()
    rows = dialog.files.rows
    assert [row.path for row in rows] == [c.path for c in window.current_tab().patch.files]
    assert all(row.kind and row.counts for row in rows)
    assert dialog.files.grab().width() > 0
    dialog.files.selectAll()
    qtbot.keyClick(dialog.files, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    assert QApplication.clipboard().text().split("\n") == [row.path for row in rows]


def test_an_entry_without_its_recovery_copy_still_lists_the_files(qtbot, window):
    add(window.store, 1)
    dialog = open_history(qtbot, window)
    assert dialog.files.rows == (FileRow("src/a.cpp"), FileRow("b.py"))
    assert not any(button.isEnabled() for button in dialog.buttons)


def test_recovery_copies_of_earlier_versions_come_in_later(qtbot, window, patch):
    folder = window.store.folder / "backups"
    folder.mkdir(exist_ok=True)
    manifest = {
        "patch": "old.patch",
        "created_utc": "20260101T100000Z",
        "repo": "/old",
        "files": [],
    }
    with zipfile.ZipFile(folder / "old.zip", "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
        archive.writestr("reviewed.patch", patch.data)
    add(window.store, 2)
    window.store.set("backups_imported", False)
    dialog = open_history(qtbot, window)
    names = [dialog.list.topLevelItem(i).text(1) for i in range(dialog.list.topLevelItemCount())]
    assert names == ["000.patch", "001.patch", "old.patch"]
    assert window.store.backups_imported()
    dialog.search.setText("old.patch")
    qtbot.waitUntil(lambda: not dialog.busy(), timeout=10000)
    assert dialog.files.rows == (FileRow("hello.cpp", "Modified", (1, 1)),)
    assert dialog.open_button.isEnabled()


def test_the_import_can_be_interrupted(qtbot, window, patch, monkeypatch):
    from patch2repo import storage

    folder = window.store.folder / "backups"
    folder.mkdir(exist_ok=True)
    for name in ("one.zip", "two.zip"):
        (folder / name).write_bytes(b"")
    window.store.set("backups_imported", False)
    begun, release = threading.Event(), threading.Event()

    def slow(file):
        begun.set()
        release.wait(20)

    monkeypatch.setattr(storage, "_from_backup", slow)
    dialog = HistoryDialog(window)
    dialog.show()
    qtbot.waitUntil(begun.is_set, timeout=10000)
    dialog.reject()
    release.set()
    qtbot.waitUntil(lambda: not window._retired, timeout=10000)
    # it starts again next time
    assert not window.store.backups_imported()


def test_a_commit_shows_up_in_its_row(qtbot, window, repo):
    applied(qtbot, window, window.current_tab())
    run(repo, "commit", "-qam", "From another program")
    add(window.store, 1)
    dialog = open_history(qtbot, window)
    texts = [dialog.list.topLevelItem(i).text(3) for i in range(2)]
    assert any("From another program" in text for text in texts)
    assert any(entry.subject == "From another program" for entry in dialog.entries)


def test_only_searched_entries_claim_that_no_commit_exists(qtbot, window):
    add(window.store, SEARCHED + 2)
    dialog = open_history(qtbot, window)
    assert dialog.list.topLevelItem(0).text(3) == "Applied, no commit found"
    assert dialog.list.topLevelItem(SEARCHED + 1).text(3) == "Applied"
    assert fate(HistoryEntry(0, "a", "b"), False)[2] == "Applied"


def test_the_size_is_kept(qtbot, window):
    dialog = open_history(qtbot, window)
    dialog.resize(900, 640)
    dialog.parts.setSizes([300, 200])
    lower = dialog.parts.sizes()[1]
    dialog.reject()
    again = open_history(qtbot, window)
    assert (again.width(), again.height()) == (900, 640)
    assert abs(again.parts.sizes()[1] - lower) <= 2


def test_many_files_stay_readable(qtbot):
    from patch2repo.components import FileList

    files = FileList()
    qtbot.addWidget(files)
    files.show_rows(tuple(FileRow(f"src/{n}.cpp", "Modified", (n, 1)) for n in range(1200)))
    assert files.count() == files.LIMIT + 1
    assert files.item(files.LIMIT).text() == "… 200 more"
    files.show_rows((FileRow("a.png", "Added", None, True), FileRow("b.txt", "Deleted", (3, 0))))
    files.show()
    files.grab()
    assert files.count() == 2
