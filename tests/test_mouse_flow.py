"""Reviewing and finishing a patch with the mouse, and the controls that belong to it."""

import json

import pytest
from conftest import run
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication, QFrame, QLabel, QWidget
from test_review_workflow import two_file_patch, wait_idle
from test_ui import make_window, ready

from patch2repo.components import SearchField, primary_text
from patch2repo.dialogs import SettingsDialog, ShortcutsDialog
from patch2repo.integration import MENU_TEXT
from patch2repo.notes import REPORT_NAME
from patch2repo.theme import stylesheet
from patch2repo.window import OPTIONS

LEFT = Qt.MouseButton.LeftButton


@pytest.fixture
def styled(qapp):
    qapp.setStyleSheet(stylesheet())
    yield
    qapp.setStyleSheet("")


def report(folder, message="Change both files", todo=()):
    data = json.dumps(
        {
            "title": "Two files",
            "status": {"state": "done"},
            "attention": [{"level": "required", "text": text} for text in todo],
            "commits": [{"patch": "sample.patch", "message": message}],
        }
    )
    (folder / REPORT_NAME).write_text(
        f'<script type="application/json" id="report-data">{data}</script>'
    )


def click_next(qtbot, window, tab):
    qtbot.mouseClick(tab.next_change, LEFT)
    wait_idle(qtbot, window)


def label(tab):
    return tab.next_change.text().strip()


def test_next_button_names_where_it_leads(qtbot, tmp_path, repo, styled):
    window = make_window(qtbot, tmp_path, repo, two_file_patch(repo))
    tab = ready(qtbot, window)
    wait_idle(qtbot, window)
    width = tab.next_change.width()
    assert label(tab) == "Next file"
    click_next(qtbot, window, tab)
    assert (tab._current, label(tab)) == (1, "Next change")
    click_next(qtbot, window, tab)
    assert (tab.diff.change_index, label(tab)) == (1, "Back to start")
    assert tab.next_change.width() == width
    qtbot.mouseClick(tab.prev_change, LEFT)
    assert (tab.diff.change_index, label(tab)) == (0, "Next change")
    click_next(qtbot, window, tab)
    click_next(qtbot, window, tab)
    assert tab._current == 0


def test_next_button_offers_the_next_patch(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    first = ready(qtbot, window)
    other = tmp_path / "other.patch"
    other.write_bytes(patch.data)
    window.open_path(str(other))
    qtbot.waitUntil(lambda: window.tab_count() == 2 and window.idle(), timeout=10000)
    second = window.tabs()[1]
    window.select_tab(first)
    second._set_reviewed(0, False)
    assert label(first) == "Next patch"
    second._set_reviewed(0, True)
    assert label(first) == "Back to start"
    second._set_reviewed(0, False)
    qtbot.mouseClick(first.next_change, LEFT)
    assert window.current_tab() is second


def test_one_click_applies_commits_pushes_and_closes(qtbot, tmp_path, repo):
    patch = two_file_patch(repo)
    remote = tmp_path / "remote.git"
    run(tmp_path, "init", "-q", "--bare", str(remote))
    run(repo, "remote", "add", "origin", str(remote))
    run(repo, "push", "-qu", "origin", "HEAD")
    report(tmp_path)
    window = make_window(qtbot, tmp_path, repo, patch)
    for key, _, default in OPTIONS:
        assert default is False
        window.set_option(key, True)
    tab = ready(qtbot, window)
    wait_idle(qtbot, window)
    before = run(repo, "rev-parse", "HEAD")
    assert not tab.ack.isChecked()
    click_next(qtbot, window, tab)
    assert not tab.apply_button.isEnabled()
    click_next(qtbot, window, tab)
    assert tab.ack.isChecked()
    assert tab.apply_button.isEnabled()
    assert run(repo, "rev-parse", "HEAD") == before
    assert run(repo, "status", "--porcelain") == b""
    assert "Click Apply, commit and push." in tab.status_label.text()
    qtbot.mouseClick(tab.apply_button, LEFT)
    qtbot.waitUntil(lambda: window.tab_count() == 0, timeout=15000)
    assert run(repo, "log", "-1", "--format=%s").strip() == b"Change both files"
    assert run(repo, "rev-parse", "HEAD") == run(repo, "rev-parse", "@{upstream}")
    assert run(remote, "rev-parse", "HEAD") == run(repo, "rev-parse", "HEAD")


def test_required_todo_stays_visible_after_the_last_step(qtbot, tmp_path, repo, patch):
    report(tmp_path, todo=["Run the database script."])
    window = make_window(qtbot, tmp_path, repo, patch)
    first = ready(qtbot, window)
    window.set_option("close_after_apply", True)
    qtbot.mouseClick(first.ack, LEFT)
    qtbot.mouseClick(first.apply_button, LEFT)
    qtbot.waitUntil(lambda: first._applied and window.idle(), timeout=10000)
    assert window.tabs() == [first]
    assert "To do: Run the database script." in first.status_label.text()


def test_automatic_confirmation_is_opt_in_and_follows_the_marks(qtbot, tmp_path, repo):
    window = make_window(qtbot, tmp_path, repo, two_file_patch(repo))
    tab = ready(qtbot, window)
    wait_idle(qtbot, window)
    tab._set_reviewed(1, True)
    assert tab.all_reviewed() and not tab.ack.isChecked()
    assert "Tick the box" in tab.status_label.text()
    window.set_option("confirm_when_reviewed", True)
    assert tab.ack.isChecked()
    tab._set_reviewed(1, False)
    assert not tab.ack.isChecked()
    tab._set_reviewed(1, True)
    assert tab.ack.isChecked()
    tab._edit_draft()
    tab.source_view.setPlainText(tab.source_view.toPlainText() + "\n")
    assert not tab.ack.isChecked()
    tab._set_reviewed(1, False)
    tab._set_reviewed(1, True)
    assert not tab.ack.isChecked()
    tab._discard_draft()


@pytest.mark.parametrize("width", (120, 240))
def test_clear_icon_is_centered_and_clears_a_failed_search(qtbot, styled, width):
    field = SearchField("search", "Find in code")
    qtbot.addWidget(field)
    field.resize(width, 30)
    field.show()
    field.setText("missing")
    button = field.clear_button
    center = button.geometry().center().y()
    assert abs(center - field.rect().center().y()) <= 1
    assert button.geometry().bottom() <= field.rect().bottom()


def test_editing_the_search_removes_the_no_match_mark(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    tab.find_text.setText("sdddd")
    tab._find()
    assert tab.find_text.property("missing") is True
    qtbot.mouseClick(tab.find_text.clear_button, LEFT)
    assert tab.find_text.text() == ""
    assert tab.find_text.property("missing") is False
    tab._find()
    assert tab.find_text.property("missing") is False


def test_edit_comes_before_reviewed(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    QApplication.processEvents()
    assert tab.edit_result_button.x() < tab.mark_button.x() < tab.editor_button.x()


def test_button_texts_have_no_mnemonic_marker():
    texts = [primary_text(commit, push) for commit in (False, True) for push in (False, True)]
    assert texts == ["Apply patch", "Apply patch", "Apply and commit", "Apply, commit and push"]
    assert MENU_TEXT == "Open with Patch2Repo"


def test_settings_use_the_menu_names_and_preview_the_button(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    ready(qtbot, window)
    dialog = SettingsDialog(window, "Commit")
    qtbot.addWidget(dialog)
    for key, text, _ in OPTIONS:
        assert dialog.options[key].text() == text
        assert dialog.values()[key] is False
    assert "Apply patch" in dialog.options_summary.text()
    dialog.options["commit_after_apply"].setChecked(True)
    dialog.options["push_after_commit"].setChecked(True)
    assert "Apply, commit and push" in dialog.options_summary.text()


def test_shortcut_rows_line_up(qtbot, tmp_path, repo, patch, styled):
    window = make_window(qtbot, tmp_path, repo, patch)
    ready(qtbot, window)
    dialog = ShortcutsDialog(window, window.shortcut_steps(), window.shortcut_columns())
    qtbot.addWidget(dialog)
    dialog.show()
    QApplication.processEvents()
    cards = dialog.findChildren(QFrame, "card")
    assert len(cards) == 4
    assert len({card.width() for card in cards}) == 1
    for card in cards:
        rows = card.findChildren(QWidget, "shortcutRow")
        starts, ends = set(), set()
        for row in rows:
            caps = row.findChildren(QLabel, "keycap")
            text = next(w for w in row.findChildren(QLabel) if w.text() and w not in caps)
            starts.add(text.x())
            ends.add(max(cap.mapTo(row, QPoint(cap.width(), 0)).x() for cap in caps))
            assert all(cap.width() >= cap.sizeHint().width() for cap in caps)
        assert len(starts) == len(ends) == 1
