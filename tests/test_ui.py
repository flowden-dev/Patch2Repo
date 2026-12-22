from conftest import run
from PySide6.QtCore import Qt

from patch2repo.storage import Store
from patch2repo.window import MainWindow


def make_window(qtbot, tmp_path, repo, patch, more=(), name="sample.patch"):
    store = Store(tmp_path / "prefs")
    store.remember(repo)
    for folder in more:
        store.remember(folder)
    path = tmp_path / name
    path.write_bytes(patch.data)
    window = MainWindow(store, str(path))
    qtbot.addWidget(window)
    window.show()
    return window


def ready(qtbot, window, tab=None):
    """Wait until a tab has a checked review and a rendered comparison, then return it."""

    def done():
        current = tab or window.current_tab()
        return bool(
            current is not None
            and current._job is None
            and current.review is not None
            and current.diff.rendered.left
        )

    qtbot.waitUntil(done, timeout=10000)
    return tab or window.current_tab()


def test_full_review_and_apply_flow(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    assert window.tab_count() == 1
    assert tab.repos.currentData() == str(repo)
    assert not tab.apply_button.isEnabled()
    assert tab.diff.left.isReadOnly()
    assert "return 1" in tab.diff.left.toPlainText()
    assert "return 2" in tab.diff.right.toPlainText()
    assert any(line.syntax for line in tab.diff.rendered.right)
    qtbot.mouseClick(tab.ack, Qt.MouseButton.LeftButton)
    assert tab.apply_button.isEnabled()
    qtbot.mouseClick(tab.apply_button, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: tab._job is None and tab._applied, timeout=10000)
    assert "applied and verified" in tab.status_label.text().lower()
    assert b"return 2" in (repo / "hello.cpp").read_bytes()
    assert tab.apply_button.text().strip() == "Commit"
    assert not run(repo, "diff", "--cached", "--name-only")


def test_draft_edit_invalidates_review_and_rechecks(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    tab.ack.setChecked(True)
    tab.tabs.setCurrentIndex(1)
    tab._edit_draft()
    assert not tab.source_view.isReadOnly()
    tab.source_view.setPlainText(tab.source_view.toPlainText().replace("return 2", "return 3"))
    assert tab._draft_dirty
    assert not tab.apply_button.isEnabled()
    assert not tab.ack.isChecked()
    tab._use_draft()
    ready(qtbot, window)
    assert "return 3" in tab.diff.right.toPlainText()
    assert not tab.ack.isChecked()
    assert b"return 2" in (tmp_path / "sample.patch").read_bytes()


def test_multiple_compatible_repos_require_choice(qtbot, tmp_path, repo, patch):
    other = tmp_path / "clone"
    run(repo, "clone", "-q", str(repo), str(other))
    run(other, "config", "core.autocrlf", "false")
    (other / "hello.cpp").unlink()
    run(other, "checkout", "--", "hello.cpp")
    window = make_window(qtbot, tmp_path, repo, patch, (other,))
    qtbot.waitUntil(
        lambda: (
            window.current_tab() is not None
            and window.current_tab()._job is None
            and "2 repositories match" in window.current_tab().status_label.text()
        ),
        timeout=10000,
    )
    tab = window.current_tab()
    assert tab.repos.currentIndex() == -1
    assert not tab.apply_button.isEnabled()
    tab.repos.setCurrentIndex(tab.repos.findData(str(repo)))
    ready(qtbot, window)


def test_new_explorer_request_opens_a_tab_without_replacing_review(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    tab.ack.setChecked(True)
    active = tab.review
    other = tmp_path / "another.patch"
    other.write_bytes(patch.data)
    window.open_path(str(other))
    qtbot.waitUntil(lambda: window.tab_count() == 2 and window.idle(), timeout=10000)
    assert tab.review is active
    assert tab.ack.isChecked()
    assert window.current_tab().title() == "another.patch"
    assert window.apply_all_button.isVisible()


def test_recheck_failed_after_file_edit_clears_apply(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    tab.ack.setChecked(True)
    (repo / "hello.cpp").write_text("incompatible\n")
    tab.check()
    qtbot.waitUntil(lambda: tab._job is None, timeout=10000)
    assert tab.review is None
    assert not tab.apply_button.isEnabled()


def test_longer_diff_pane_can_scroll_past_shorter_pane(qtbot):
    from patch2repo.diff import Line, Rendered
    from patch2repo.widgets import DiffView

    view = DiffView()
    qtbot.addWidget(view)
    view.resize(700, 400)
    view.show()
    view.show_render(Rendered((Line("short", 1),), (Line("x" * 300, 1),), (), ""))
    qtbot.waitUntil(lambda: view.right.horizontalScrollBar().maximum() > 100)
    bar = view.right.horizontalScrollBar()
    bar.setValue(bar.maximum())
    assert bar.value() == bar.maximum()
    assert view.left.horizontalScrollBar().value() == 0


def test_patch_still_opens_when_git_is_missing(qtbot, tmp_path, patch, monkeypatch):
    from patch2repo import window as module
    from patch2repo.git import GitError

    def missing(*_):
        raise GitError("Git is missing")

    monkeypatch.setattr(module, "Git", missing)
    path = tmp_path / "open-even-without-git.patch"
    path.write_bytes(patch.data)
    widget = MainWindow(Store(tmp_path / "preferences"), str(path))
    qtbot.addWidget(widget)
    widget.show()
    qtbot.waitUntil(lambda: widget.idle() and widget.tab_count() == 1, timeout=10000)
    tab = widget.current_tab()
    qtbot.waitUntil(lambda: "Git was not found" in tab.status_label.text(), timeout=10000)
    assert tab.patch.data == patch.data
    assert not tab.apply_button.isEnabled()
