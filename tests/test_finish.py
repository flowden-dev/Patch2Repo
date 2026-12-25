"""Finishing a patch: commit and push once, what is left to do, Close, undo and history."""

import pytest
from conftest import run
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication
from test_mouse_flow import report
from test_review_workflow import two_file_patch, wait_idle
from test_ui import make_window, ready

from patch2repo.dialogs import ShortcutsDialog
from patch2repo.history import HistoryDialog
from patch2repo.review import TAB_COMMIT, TAB_COMPARE, TAB_NOTES
from patch2repo.window import KEYS

LEFT = Qt.MouseButton.LeftButton


@pytest.fixture
def remote(tmp_path, repo):
    folder = tmp_path / "remote.git"
    run(tmp_path, "init", "-q", "--bare", str(folder))
    run(repo, "remote", "add", "origin", str(folder))
    run(repo, "push", "-qu", "origin", "HEAD")
    return folder


def elsewhere(qtbot, tmp_path, repo, patch, message="Return two", todo=()):
    """A window whose repository is normally committed in another program."""
    report(tmp_path, message, todo)
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    wait_idle(qtbot, window)
    window.set_commits_elsewhere(tab.target(), True)
    return window, tab


def applied(qtbot, window, tab):
    tab.ack.setChecked(True)
    qtbot.mouseClick(tab.apply_button, LEFT)
    qtbot.waitUntil(lambda: tab._applied and window.idle(), timeout=10000)


def test_one_click_commits_and_pushes_a_repository_that_only_applies(
    qtbot, tmp_path, repo, patch, remote
):
    window, tab = elsewhere(qtbot, tmp_path, repo, patch, todo=["Restart the server."])
    assert tab.once_button.isVisible()
    assert tab.once_button.text().strip() == "Apply, commit, push"
    assert not tab.once_button.isEnabled()
    tab.ack.setChecked(True)
    assert tab.apply_button.text().strip() == "Apply patch"
    qtbot.mouseClick(tab.once_button, LEFT)
    qtbot.waitUntil(lambda: tab.stage == "pushed" and window.idle(), timeout=15000)
    assert run(repo, "log", "-1", "--format=%s").strip() == b"Return two"
    assert run(remote, "rev-parse", "HEAD") == run(repo, "rev-parse", "HEAD")
    # the setting itself stays
    assert tab.commits_elsewhere()
    assert not tab.once_button.isVisible()
    assert tab.tabs.currentIndex() == TAB_NOTES
    assert tab.finish_button.property("ready") is True


def test_apply_first_then_commit_and_push_here(qtbot, tmp_path, repo, patch, remote):
    window, tab = elsewhere(qtbot, tmp_path, repo, patch)
    applied(qtbot, window, tab)
    head = run(repo, "rev-parse", "HEAD")
    assert tab.once_button.text().strip() == "Commit and push"
    qtbot.keyClick(window, Qt.Key.Key_Return, Qt.KeyboardModifier.AltModifier)
    qtbot.waitUntil(lambda: tab.stage == "pushed" and window.idle(), timeout=15000)
    assert run(repo, "rev-parse", "HEAD~1") == head
    entry = window.store.history()[0]
    assert (entry.subject, entry.pushed) == ("Return two", True)
    assert run(repo, "rev-parse", "HEAD").decode().strip() == entry.commit_id


def test_going_through_needs_a_message_and_a_review(qtbot, tmp_path, repo, patch, remote):
    window, tab = elsewhere(qtbot, tmp_path, repo, patch)
    assert not tab.go_through()
    tab.commit_panel.editor.setPlainText("")
    tab.ack.setChecked(True)
    assert not tab.go_through()
    assert tab.tabs.currentIndex() == TAB_COMMIT
    assert "commit message first" in tab.status_label.text()
    assert not run(repo, "status", "--porcelain")
    assert not tab._through


def test_going_through_without_a_server_stops_after_the_commit(qtbot, tmp_path, repo, patch):
    window, tab = elsewhere(qtbot, tmp_path, repo, patch)
    tab.ack.setChecked(True)
    assert tab.go_through()
    qtbot.waitUntil(lambda: tab.stage == "committed" and window.idle(), timeout=15000)
    assert "not on a server yet" in tab.status_label.text()
    assert not tab._through


def test_failed_push_can_be_repeated(qtbot, tmp_path, repo, patch, remote):
    window, tab = elsewhere(qtbot, tmp_path, repo, patch)
    moved = remote.with_name("away.git")
    remote.rename(moved)
    tab.ack.setChecked(True)
    assert tab.go_through()
    qtbot.waitUntil(lambda: tab.stage == "committed" and window.idle(), timeout=20000)
    assert not tab._through
    assert tab.status.tone in ("warn", "error")
    assert tab.finish_button.property("ready") is not True
    moved.rename(remote)
    assert tab.can_go_through()
    assert tab.go_through()
    qtbot.waitUntil(lambda: tab.stage == "pushed" and window.idle(), timeout=20000)


def test_repositories_without_the_setting_have_no_second_button(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    assert not tab.once_button.isVisible()
    assert tab.finish_button.isVisible()


def test_tab_closes_after_going_through_when_nothing_is_left(qtbot, tmp_path, repo, patch, remote):
    window, tab = elsewhere(qtbot, tmp_path, repo, patch)
    window.set_option("close_after_apply", True)
    tab.ack.setChecked(True)
    tab.go_through()
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=15000)
    assert run(remote, "rev-parse", "HEAD") == run(repo, "rev-parse", "HEAD")


def test_what_is_left_to_do_opens_by_itself_next_to_close(qtbot, tmp_path, repo, patch):
    window, tab = elsewhere(qtbot, tmp_path, repo, patch, todo=["Run the script.", "Restart."])
    window.set_option("close_after_apply", True)
    assert tab.tabs.currentIndex() == TAB_COMPARE
    applied(qtbot, window, tab)
    assert tab in window.tabs()
    assert tab.tabs.currentIndex() == TAB_NOTES
    # the two buttons are neighbours, so the pointer hardly moves
    apply = tab.apply_button.mapToGlobal(QPoint(0, 0))
    close = tab.finish_button.mapToGlobal(QPoint(0, 0))
    assert 0 <= close.x() - apply.x() < 500
    assert abs(close.y() - apply.y()) < 6
    # going back to the code is not undone by the next event
    tab.tabs.setCurrentIndex(TAB_COMPARE)
    qtbot.wait(50)
    assert tab.tabs.currentIndex() == TAB_COMPARE
    qtbot.mouseClick(tab.finish_button, LEFT)
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=5000)


def test_close_goes_to_the_next_patch_and_then_leaves(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    first = ready(qtbot, window)
    other = tmp_path / "other.patch"
    other.write_bytes(patch.data)
    window.open_path(str(other))
    qtbot.waitUntil(lambda: window.tab_count() == 2 and window.idle(), timeout=10000)
    assert "this patch" in window.current_tab().finish_button.toolTip()
    qtbot.keyClick(window, Qt.Key.Key_Q, Qt.KeyboardModifier.ControlModifier)
    qtbot.waitUntil(lambda: window.tabs() == [first])
    assert window.isVisible()
    first._controls()
    assert "Patch2Repo" in first.finish_button.toolTip()
    qtbot.keyClick(window, Qt.Key.Key_Q, Qt.KeyboardModifier.ControlModifier)
    qtbot.waitUntil(lambda: not window.isVisible())


def test_undo_brings_the_review_back(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    before = (repo / "hello.cpp").read_bytes()
    assert not tab.undo_button.isVisible()
    applied(qtbot, window, tab)
    assert tab.undo_button.isVisible()
    qtbot.mouseClick(tab.undo_button, LEFT)
    qtbot.waitUntil(lambda: not tab._applied and window.idle(), timeout=10000)
    assert (repo / "hello.cpp").read_bytes() == before
    assert "Undone. 1 file is back" in tab.status_label.text()
    assert not tab.ack.isChecked()
    assert not tab.undo_button.isVisible()
    assert window.store.history()[0].undone
    # the same patch can be applied again
    applied(qtbot, window, tab)
    assert b"return 2" in (repo / "hello.cpp").read_bytes()
    assert [entry.undone for entry in window.store.history()] == [False, True]


def test_undo_explains_why_it_does_nothing(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    applied(qtbot, window, tab)
    (repo / "hello.cpp").write_bytes(b"int main() {\n    return 9;\n}\n")
    tab.undo_apply()
    wait_idle(qtbot, window)
    assert "hello.cpp changed since the patch was applied" in tab.status_label.text()
    assert (repo / "hello.cpp").read_bytes().count(b"return 9") == 1
    assert tab._applied


def test_undo_rechecks_a_patch_that_builds_on_it(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    first = ready(qtbot, window)
    applied(qtbot, window, first)
    (repo / "hello.cpp").write_bytes(b"int main() {\n    return 3;\n}\n")
    raw = run(repo, "diff", "--binary").replace(b"return 1", b"return 2")
    (repo / "hello.cpp").write_bytes(b"int main() {\n    return 2;\n}\n")
    other = tmp_path / "next.patch"
    other.write_bytes(raw)
    window.open_path(str(other))
    qtbot.waitUntil(lambda: window.tab_count() == 2 and window.idle(), timeout=10000)
    second = window.tabs()[1]
    qtbot.waitUntil(lambda: second.review is not None and window.idle(), timeout=10000)
    first.undo_apply()
    qtbot.waitUntil(lambda: not first._applied and window.idle(), timeout=10000)
    qtbot.waitUntil(lambda: second.review is None and window.idle(), timeout=10000)
    assert not second.apply_button.isEnabled()


def test_undo_survives_closing_and_opening_the_patch(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    applied(qtbot, window, tab)
    window.close_tab(tab)
    window.open_path(str(tmp_path / "sample.patch"))
    qtbot.waitUntil(
        lambda: bool(window.tabs() and window.current_tab()._applied and window.idle()),
        timeout=10000,
    )
    again = window.current_tab()
    assert again.can_undo()
    again.undo_apply()
    qtbot.waitUntil(lambda: not again._applied and window.idle(), timeout=10000)
    assert not run(repo, "status", "--porcelain")
    assert window.store.history()[0].undone


def test_history_searches_undoes_and_opens(qtbot, tmp_path, repo):
    patch = two_file_patch(repo)
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    applied(qtbot, window, tab)
    window.close_tab(tab)
    dialog = HistoryDialog(window)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog._job is None, timeout=10000)
    assert dialog.list.topLevelItemCount() == 1
    dialog.search.setText("nothing like this")
    assert dialog.current() is None
    assert not dialog.undo_button.isEnabled()
    dialog.search.setText(f"{repo.name.split()[0]} hello")
    assert dialog.current() is not None
    assert dialog.undo_button.isEnabled()
    qtbot.mouseClick(dialog.undo_button, LEFT)
    qtbot.waitUntil(lambda: window.store.history()[0].undone, timeout=10000)
    qtbot.waitUntil(lambda: window.idle() and dialog._job is None, timeout=10000)
    assert not run(repo, "status", "--porcelain")
    assert not dialog.undo_button.isEnabled()
    qtbot.mouseClick(dialog.open_button, LEFT)
    opened = ready(qtbot, window)
    assert opened.patch.data == patch.data
    assert not dialog.isVisible()
    # it has no file, so the editor saves into this window only
    assert opened.source.file is None


def test_history_finds_a_commit_from_another_program(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    applied(qtbot, window, tab)
    window.close_tab(tab)
    run(repo, "commit", "-qam", "From another program")
    dialog = HistoryDialog(window)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: bool(window.store.history()[0].commit_id), timeout=10000)
    qtbot.waitUntil(lambda: dialog._job is None, timeout=10000)
    assert window.store.history()[0].subject == "From another program"
    assert not dialog.undo_button.isEnabled()
    dialog._copy()
    assert QApplication.clipboard().text() == window.store.history()[0].commit_id


def test_history_undo_keeps_an_open_tab_in_step(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    applied(qtbot, window, tab)
    dialog = HistoryDialog(window)
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: dialog._job is None, timeout=10000)
    dialog._undo()
    qtbot.waitUntil(lambda: not tab._applied and window.idle(), timeout=10000)
    assert not run(repo, "status", "--porcelain")
    assert dialog.entries[0].undone


def test_history_entry_without_its_recovery_copy(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    applied(qtbot, window, tab)
    tab._last_backup.unlink()
    window.close_tab(tab)
    entry = window.store.history()[0]
    assert "no longer exists" in window.open_entry(entry)
    problems = []
    window.undo_entry(entry, problems.append)
    qtbot.waitUntil(lambda: bool(problems), timeout=10000)
    assert "no longer exists" in problems[0]
    assert b"return 2" in (repo / "hello.cpp").read_bytes()


def test_every_shortcut_is_unique_and_in_the_window(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    ready(qtbot, window)
    values = list(KEYS.values())
    assert len(values) == len(set(values))
    listed = {
        keys for column in window.shortcut_columns() for _, rows in column for _, _, keys in rows
    }
    listed |= {step[-1] for step in window.shortcut_steps()}
    text = str(listed) + str(window.shortcut_steps())
    for name in ("declaration", "usages", "remark", "copy_remarks", "cleanup", "agent"):
        assert KEYS[name] in listed, name
    for name in ("through", "undo", "finish", "history"):
        assert KEYS[name] in text, name
    dialog = ShortcutsDialog(window, window.shortcut_steps(), window.shortcut_columns())
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.width() <= 1280
    assert dialog.height() <= 720


@pytest.mark.parametrize("width", [980, 1100, 1300, 1700])
def test_bottom_bar_always_fits(qtbot, tmp_path, repo, patch, width):
    window, tab = elsewhere(qtbot, tmp_path, repo, patch)
    window.resize(width, 700)
    applied(qtbot, window, tab)
    qtbot.wait(20)
    shown = [
        button
        for button in (
            tab.copy_commit_button,
            tab.backup_button,
            tab.undo_button,
            tab.apply_button,
            tab.once_button,
            tab.finish_button,
        )
        if button.isVisible()
    ]
    assert len(shown) == 6
    edges = [
        (b.mapTo(tab, QPoint(0, 0)).x(), b.mapTo(tab, QPoint(b.width(), 0)).x()) for b in shown
    ]
    assert all(a[1] <= b[0] for a, b in zip(edges, edges[1:], strict=False))
    assert edges[-1][1] <= tab.width()
    assert all(b.width() >= b.sizeHint().width() - 1 for b in shown)
