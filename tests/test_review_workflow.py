"""Keyboard review flow, review progress, queue order and patch notes."""

import json

from conftest import run
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from test_ui import make_window, ready

from patchtorepo.notes import REPORT_NAME
from patchtorepo.patch import Patch
from patchtorepo.storage import Store
from patchtorepo.window import MainWindow, natural_key


def two_file_patch(repo) -> Patch:
    lines = "".join(f"line {i}\n" for i in range(40))
    (repo / "notes.py").write_text(lines)
    run(repo, "add", "notes.py")
    run(repo, "commit", "-qm", "second file")
    (repo / "hello.cpp").write_bytes(b"int main() {\n    return 2;\n}\n")
    (repo / "notes.py").write_text(
        lines.replace("line 3\n", "line three\n").replace("line 30\n", "line thirty\n")
    )
    raw = run(repo, "diff", "--binary")
    run(repo, "checkout", "--", ".")
    return Patch.parse(raw, "two.patch")


def wait_idle(qtbot, window):
    qtbot.waitUntil(window.idle, timeout=10000)


def test_f8_walks_every_change_across_files_and_tracks_review(qtbot, tmp_path, repo):
    patch = two_file_patch(repo)
    window = make_window(qtbot, tmp_path, repo, patch)
    ready(qtbot, window)
    assert window._current == 0
    assert 0 in window._reviewed
    assert window.viewed.text() == "1/2 reviewed"
    window._step_change(1)
    wait_idle(qtbot, window)
    qtbot.waitUntil(lambda: window._current == 1 and bool(window.diff.rendered.changes))
    assert window.diff.change_index == 0
    assert 1 not in window._reviewed
    window._step_change(1)
    assert window.diff.change_index == 1
    assert window._reviewed == {0, 1}
    assert window.ack.property("ready") is True
    assert "All 2 files reviewed" in window.status_label.text()
    window._step_change(-1)
    window._step_change(-1)
    wait_idle(qtbot, window)
    qtbot.waitUntil(lambda: window._current == 0)
    window._step_change(-1)
    wait_idle(qtbot, window)
    qtbot.waitUntil(lambda: window._current == 1)
    assert window.diff.change_index == 1
    assert "Wrapped" in window.status_label.text()


def test_review_marks_toggle_by_keyboard_and_reset_on_check(qtbot, tmp_path, repo):
    patch = two_file_patch(repo)
    window = make_window(qtbot, tmp_path, repo, patch)
    ready(qtbot, window)
    window.files.setFocus()
    qtbot.keyClick(window.files, Qt.Key.Key_Space)
    assert 0 not in window._reviewed
    assert not window.mark_button.isChecked()
    window._toggle_mark()
    assert 0 in window._reviewed
    assert window.mark_button.isChecked()
    window._step_file(1)
    wait_idle(qtbot, window)
    qtbot.waitUntil(lambda: window._current == 1)
    window.check()
    ready(qtbot, window)
    assert window._reviewed == {0}
    assert window.files.topLevelItem(1).data(0, Qt.ItemDataRole.UserRole + 1)[5] == "new"


def test_queue_is_naturally_sorted_and_ignores_duplicates(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    ready(qtbot, window)
    for name in ("10-last.patch", "2-second.patch", "1-first.patch", "2-second.patch"):
        window.enqueue(str(tmp_path / name))
    assert [p.rsplit("/", 1)[-1].rsplit("\\", 1)[-1] for p in window._queue] == [
        "1-first.patch",
        "2-second.patch",
        "10-last.patch",
    ]
    window.enqueue(str(tmp_path / "sample.patch"))
    assert len(window._queue) == 3
    assert sorted(["b10", "b9", "a"], key=natural_key) == ["a", "b9", "b10"]


def test_patch_opens_directly_after_an_apply(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    ready(qtbot, window)
    window.ack.setChecked(True)
    window.apply()
    qtbot.waitUntil(lambda: window._job is None and window._applied, timeout=10000)
    following = tmp_path / "following.patch"
    following.write_bytes(patch.data)
    window.enqueue(str(following))
    qtbot.waitUntil(lambda: window.patch_path == following, timeout=10000)
    assert not window._queue


def test_report_notes_and_commit_message_copy(qtbot, tmp_path, repo, patch):
    report = {
        "title": "Return two",
        "status": {"state": "done"},
        "attention": [{"level": "required", "text": "Rebuild."}],
        "commits": [{"patch": "sample.patch", "message": "Return two from main"}],
    }
    data = json.dumps(report).replace("<", "\\u003c")
    (tmp_path / REPORT_NAME).write_text(
        f'<script type="application/json" id="report-data">{data}</script>'
    )
    window = make_window(qtbot, tmp_path, repo, patch)
    ready(qtbot, window)
    assert window.notes.title == "Return two"
    assert window.note_title.text() == "Return two"
    assert window.tabs.tabText(2) == "Notes  1"
    assert window.copy_commit_button.isVisible()
    QApplication.clipboard().setText("")
    window.ack.setChecked(True)
    window.apply()
    qtbot.waitUntil(lambda: window._job is None and window._applied, timeout=10000)
    assert QApplication.clipboard().text() == "Return two from main"
    assert "Commit message copied" in window.status_label.text()


def test_empty_state_scan_strip_and_dock(qtbot, tmp_path, repo, patch):
    store = Store(tmp_path / "prefs")
    store.remember(repo)
    window = MainWindow(store)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(lambda: window.idle() and window.engine is not None, timeout=10000)
    assert window.stack.currentIndex() == 0
    assert not window.dock.isVisible()
    assert "1 saved repository" in window.empty.facts.text()
    path = tmp_path / "sample.patch"
    path.write_bytes(patch.data)
    window.open_path(str(path))
    ready(qtbot, window)
    assert window.stack.currentIndex() == 1
    assert window.dock.isVisible()
    assert [cell[2] for cell in window.scan_strip.cells] == ["ready"]
    assert window.scan_strip.selected == str(repo)
