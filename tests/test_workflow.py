import pytest
from conftest import run
from PySide6.QtTest import QSignalSpy
from PySide6.QtWidgets import QLabel, QMessageBox
from test_ui import make_window, ready

from patch2repo.dialogs import SettingsDialog
from patch2repo.diff import Line, Rendered
from patch2repo.engine import Applied
from patch2repo.patch import PatchError
from patch2repo.widgets import DiffView
from patch2repo.window import MainWindow


@pytest.mark.parametrize("side", ["left", "right"])
@pytest.mark.parametrize("axis", ["horizontal", "vertical"])
def test_partner_editor_scrolls_without_focus_change(qtbot, side, axis):
    view = DiffView()
    qtbot.addWidget(view)
    view.resize(900, 500)
    view.show()
    rows = tuple(Line(f"{i:04d} " + "abcdef " * 100, i + 1) for i in range(150))
    view.show_render(Rendered(rows, rows, (), ""))
    source = getattr(view, side)
    target = view.right if side == "left" else view.left
    source.setFocus()
    get_bar = f"{axis}ScrollBar"
    a, b = getattr(source, get_bar)(), getattr(target, get_bar)()
    qtbot.waitUntil(lambda: min(a.maximum(), b.maximum()) > 30)
    updates = QSignalSpy(target.updateRequest)
    a.setValue(30)
    assert b.value() == 30
    assert updates.count() > 0  # Qt must scroll the viewport, not just move the thumb
    a.setValue(0)
    assert b.value() == 0
    assert updates.count() > 1


@pytest.mark.parametrize("second", [False, True])
def test_close_when_done_waits_for_the_commit(qtbot, tmp_path, repo, patch, second):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    window.set_option("close_after_apply", True)
    if second:
        other = tmp_path / "other.patch"
        other.write_bytes(patch.data)
        window.open_path(str(other))
        qtbot.waitUntil(lambda: window.tab_count() == 2 and window.idle(), timeout=10000)
        window.select_tab(tab)
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: tab._applied and window.idle(), timeout=10000)
    qtbot.wait(30)
    assert tab in window.tabs()
    assert "Not committed yet" in tab.status_label.text()
    assert tab.apply_button.text().strip() == "Commit"
    tab.commit_panel.editor.setPlainText("Return two")
    tab.commit()
    if second:
        qtbot.waitUntil(lambda: window.tab_count() == 1 and window.idle(), timeout=10000)
        assert window.isVisible()
    else:
        qtbot.waitUntil(lambda: not window.isVisible(), timeout=10000)
    assert run(repo, "log", "-1", "--format=%s").strip() == b"Return two"


def test_push_and_commit_switches_stay_consistent(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    ready(qtbot, window)
    window._option_actions["push_after_commit"].setChecked(True)
    assert window.option("commit_after_apply")
    assert window._option_actions["commit_after_apply"].isChecked()
    assert window.store.get("commit_after_apply") is True
    window._option_actions["commit_after_apply"].setChecked(False)
    assert not window.option("push_after_commit")
    assert not window._option_actions["push_after_commit"].isChecked()
    dialog = SettingsDialog(window)
    qtbot.addWidget(dialog)
    dialog.options["push_after_commit"].setChecked(True)
    assert dialog.options["commit_after_apply"].isChecked()
    dialog.options["commit_after_apply"].setChecked(False)
    assert not dialog.options["push_after_commit"].isChecked()


@pytest.mark.parametrize("result", ["failure", "unverified"])
def test_close_option_does_not_hide_apply_problems(
    qtbot, tmp_path, repo, patch, monkeypatch, result
):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    window.set_option("close_after_apply", True)

    def apply(*_):
        if result == "failure":
            raise PatchError("simulated apply failure")
        return Applied(tmp_path / "backup.zip", "verification mismatch", False)

    monkeypatch.setattr(window.engine, "apply", apply)
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: tab._job is None)
    qtbot.wait(30)
    assert window.isVisible()
    assert window.tab_count() == 1
    assert tab.status.tone in ("warn", "error")
    if result == "failure":
        assert "Nothing was applied: simulated apply failure." in tab.status_label.text()
        assert tab.apply_button.isEnabled()


def test_options_persist_and_save_failure_reverts(qtbot, tmp_path, repo, patch, monkeypatch):
    window = make_window(qtbot, tmp_path, repo, patch)
    ready(qtbot, window)
    window._option_actions["close_after_apply"].setChecked(True)
    window._option_actions["commit_after_apply"].setChecked(True)
    other = MainWindow(window.store)
    qtbot.addWidget(other)
    other.show()
    qtbot.waitUntil(lambda: other._job is None and other.engine is not None)
    assert other.option("close_after_apply")
    assert other.option("commit_after_apply")
    assert not other.option("push_after_commit")
    other.close()

    def fail(*args):
        raise OSError("disk full")

    monkeypatch.setattr(window.store, "set_many", fail)
    monkeypatch.setattr(QMessageBox, "warning", lambda *args: None)
    window._option_actions["close_after_apply"].setChecked(False)
    assert window._option_actions["close_after_apply"].isChecked()
    assert window.option("close_after_apply")
    assert "could not be saved" in window.current_tab().status_label.text()


def test_primary_label_follows_commit_options(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    tab.commit_panel.editor.setPlainText("Return two")
    assert tab.apply_button.text().strip() == "Apply patch"
    window.set_option("commit_after_apply", True)
    assert tab.apply_button.text().strip() == "Apply and commit"
    window.set_option("push_after_commit", True)
    assert tab.apply_button.text().strip() == "Apply, commit and push"
    tab.commit_panel.editor.setPlainText("")
    assert tab.apply_button.text().strip() == "Apply patch"


def test_footer_controls_are_adjacent_and_tagline_removed(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    window.resize(960, 620)
    qtbot.wait(30)
    assert not any(label.text() == "Review. Check. Apply." for label in window.findChildren(QLabel))
    ack_right = tab.ack.mapTo(window, tab.ack.rect().topRight()).x()
    apply_left = tab.apply_button.mapTo(window, tab.apply_button.rect().topLeft()).x()
    assert 0 <= apply_left - ack_right <= 25
    assert tab.ack.nextInFocusChain() == tab.apply_button
