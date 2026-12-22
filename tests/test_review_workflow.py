"""Keyboard review flow, review progress, patch tabs and patch notes."""

import json

from conftest import run
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from test_ui import make_window, ready

from patch2repo.notes import REPORT_NAME
from patch2repo.patch import Patch
from patch2repo.storage import Store
from patch2repo.window import MainWindow, natural_key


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
    tab = ready(qtbot, window)
    assert tab._current == 0
    assert 0 in tab._reviewed
    assert tab.viewed.text() == "1/2 reviewed"
    tab._step_change(1)
    wait_idle(qtbot, window)
    qtbot.waitUntil(lambda: tab._current == 1 and bool(tab.diff.rendered.changes))
    assert tab.diff.change_index == 0
    assert 1 not in tab._reviewed
    tab._step_change(1)
    assert tab.diff.change_index == 1
    assert tab._reviewed == {0, 1}
    assert tab.ack.property("ready") is True
    assert "All 2 files reviewed" in tab.status_label.text()
    tab._step_change(-1)
    tab._step_change(-1)
    wait_idle(qtbot, window)
    qtbot.waitUntil(lambda: tab._current == 0)
    tab._step_change(-1)
    wait_idle(qtbot, window)
    qtbot.waitUntil(lambda: tab._current == 1)
    assert tab.diff.change_index == 1
    assert "Wrapped" in tab.status_label.text()


def test_review_marks_toggle_by_keyboard_and_reset_on_check(qtbot, tmp_path, repo):
    patch = two_file_patch(repo)
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    tab.files.setFocus()
    qtbot.keyClick(tab.files, Qt.Key.Key_Space)
    assert 0 not in tab._reviewed
    assert not tab.mark_button.isChecked()
    tab._toggle_mark()
    assert 0 in tab._reviewed
    assert tab.mark_button.isChecked()
    tab._step_file(1)
    wait_idle(qtbot, window)
    qtbot.waitUntil(lambda: tab._current == 1)
    tab.check()
    ready(qtbot, window)
    assert tab._reviewed == {0}
    assert tab.files.topLevelItem(1).data(0, Qt.ItemDataRole.UserRole + 1)[5] == "new"


def test_folder_opens_tabs_in_natural_order_and_ignores_duplicates(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    ready(qtbot, window)
    folder = tmp_path / "bundle"
    folder.mkdir()
    for name in ("10-last.patch", "2-second.patch", "1-first.patch"):
        (folder / name).write_bytes(patch.data)
    window.open_path(str(folder))
    window.open_path(str(folder / "2-second.patch"))
    window.open_path(str(tmp_path / "sample.patch"))
    wait_idle(qtbot, window)
    assert [t.title() for t in window.tabs()] == [
        "sample.patch",
        "1-first.patch",
        "2-second.patch",
        "10-last.patch",
    ]
    assert window.current_tab().title() == "sample.patch"
    assert sorted(["b10", "b9", "a"], key=natural_key) == ["a", "b9", "b10"]


def test_a_second_patch_opens_beside_an_applied_one(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: tab._job is None and tab._applied, timeout=10000)
    following = tmp_path / "following.patch"
    following.write_bytes(patch.data)
    window.open_path(str(following))
    qtbot.waitUntil(lambda: window.tab_count() == 2 and window.idle(), timeout=10000)
    assert window.current_tab().source.file == following
    assert tab._applied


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
    tab = ready(qtbot, window)
    assert tab.notes.title == "Return two"
    assert tab.note_title.text() == "Return two"
    assert tab.tabs.tabText(2) == "Notes  1"
    assert tab.copy_commit_button.isVisible()
    assert tab.commit_panel.message() == "Return two from main"
    QApplication.clipboard().setText("")
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: tab._job is None and tab._applied, timeout=10000)
    assert QApplication.clipboard().text() == "Return two from main"
    assert "Commit message copied" in tab.status_label.text()
    assert "To do: Rebuild." in tab.status_label.text()


def test_empty_state_scan_strip_and_dock(qtbot, tmp_path, repo, patch):
    store = Store(tmp_path / "prefs")
    store.remember(repo)
    window = MainWindow(store)
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(lambda: window.idle() and window.engine is not None, timeout=10000)
    assert window.stack.currentWidget() is window.empty
    assert not window.tab_bar.isVisible()
    assert "1 saved repository" in window.empty.facts.text()
    path = tmp_path / "sample.patch"
    path.write_bytes(patch.data)
    window.open_path(str(path))
    tab = ready(qtbot, window)
    assert window.stack.currentWidget() is tab
    assert window.tab_bar.isVisible()
    assert tab.dock.isVisible()
    assert [cell[2] for cell in tab.scan_strip.cells] == ["ready"]
    assert tab.scan_strip.selected == str(repo)
    window.close_current()
    assert window.tab_count() == 0
    assert window.stack.currentWidget() is window.empty
