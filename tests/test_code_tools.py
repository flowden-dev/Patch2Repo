"""Looking up names, review comments, comment removal and messages in a patch tab."""

import zipfile

import pytest
from conftest import run
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication, QDialog
from test_mouse_flow import report
from test_review_workflow import wait_idle
from test_ui import make_window, ready

from patch2repo import dialogs
from patch2repo.dialogs import CleanupDialog, ProblemDialog
from patch2repo.patch import Patch
from patch2repo.review import TAB_COMPARE, TAB_NOTES
from patch2repo.storage import Store
from patch2repo.window import KEYS, MainWindow

LEFT = Qt.MouseButton.LeftButton
HEADER = """#pragma once

class Hub {
public:
    // stores a value
    void record(int value);
    int total = 0;
};
"""
SOURCE = """#include "hub.hpp"

void Hub::record(int value) {
    total += value;
    puts("done");
}
"""
CALLER = '#include "hub.hpp"\n\nint main() {\n    Hub hub;\n    hub.record(1);\n    return 0;\n}\n'
NEW_HEADER = HEADER.replace("int value);", "int value, bool force);")
NEW_SOURCE = """#include "hub.hpp"

// keeps the newest value
void Hub::record(int value, bool force) {
    if (force)  // always wins
        total = 0;
    total += value;
    puts("done");
}
"""


@pytest.fixture
def hub(repo):
    files = {"hub.hpp": HEADER, "hub.cpp": SOURCE, "main.cpp": CALLER, "notes.txt": "record\n"}
    for name, text in files.items():
        (repo / name).write_text(text, newline="\n")
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "hub")
    (repo / "hub.hpp").write_text(NEW_HEADER, newline="\n")
    (repo / "hub.cpp").write_text(NEW_SOURCE, newline="\n")
    (repo / "notes.txt").write_text("record\nmore\n", newline="\n")
    raw = run(repo, "diff", "--binary")
    run(repo, "checkout", "--", ".")
    return Patch.parse(raw, "sample.patch")


@pytest.fixture
def window(qtbot, tmp_path, repo, hub):
    window = make_window(qtbot, tmp_path, repo, hub)
    window.resize(1400, 860)
    ready(qtbot, window)
    wait_idle(qtbot, window)
    return window


def show(qtbot, window, path):
    tab = window.current_tab()
    index = next(i for i, c in enumerate(tab.patch.files) if c.path == path)
    tab._select_file(index)
    qtbot.waitUntil(lambda: tab._current == index and tab._active_render is None, timeout=5000)
    wait_idle(qtbot, window)
    return tab


def spot(tab, needle, after=True):
    editor = tab.diff.right if after else tab.diff.left
    for row, line in enumerate(editor.lines):
        if needle in line.text:
            return row, line.text.index(needle)
    raise AssertionError(needle)


def answered(tab):
    popup = tab.tools.popup
    return popup is not None and popup.found is not None and not tab.tools._jobs


def look_up(qtbot, tab, what, needle, after=True):
    row, column = spot(tab, needle, after)
    tab.tools.look_up(what, after, row, column + 1)
    qtbot.waitUntil(lambda: answered(tab), timeout=10000)
    return tab.tools.popup


# names


def test_declaration_popup_opens_and_closes_with_a_key(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    popup = look_up(qtbot, tab, "declaration", "total +=")
    assert popup.isVisible()
    assert popup.found.declarations[0].signature == "int total = 0"
    assert popup.code.lines[popup.code.textCursor().blockNumber()].text.strip() == "int total = 0;"
    qtbot.keyClick(popup.code, Qt.Key.Key_Escape)
    assert not popup.isVisible()
    assert tab.tabs.currentIndex() == TAB_COMPARE
    assert tab.current_change().path == "hub.cpp"


def test_usages_mark_what_the_patch_leaves_alone(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    popup = look_up(qtbot, tab, "usages", "record")
    assert popup.untouched_chip.text().strip() == "1 not changed"
    # it starts at the forgotten caller
    assert popup.current().path == "main.cpp"
    popup.untouched_chip.click()
    assert [u.path for u in popup._usages()] == ["main.cpp"]
    assert "1 more in comments and text" not in popup.extra.text()
    # main.cpp is not part of the patch, so there is nothing to jump to
    assert not popup.go_button.isEnabled()
    assert popup.editor_button.isEnabled()


def test_a_key_switches_between_declaration_and_usages(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    popup = look_up(qtbot, tab, "declaration", "record")
    name = popup.found.name
    popup._asked("usages")
    qtbot.waitUntil(lambda: answered(tab), timeout=10000)
    assert (popup.mode, popup.found.name) == ("usages", name)
    popup._asked("declaration")
    qtbot.waitUntil(lambda: answered(tab), timeout=10000)
    assert (popup.mode, popup.found.name) == ("declaration", name)


def test_following_names_inside_the_popup_and_back(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    popup = look_up(qtbot, tab, "declaration", "total +=")
    qtbot.waitUntil(lambda: bool(popup.code.lines) and popup.pages.currentIndex() == 0)
    row = next(i for i, line in enumerate(popup.code.lines) if "class Hub" in line.text)
    popup._asked("usages", row, 7)
    qtbot.waitUntil(lambda: answered(tab) and popup.found.name == "Hub", timeout=10000)
    assert popup.back_button.isVisibleTo(popup)
    popup.back()
    qtbot.waitUntil(lambda: popup.found.name == "total")
    # a keyword leads nowhere and keeps the place
    qtbot.waitUntil(lambda: bool(popup.code.lines) and popup.pages.currentIndex() == 0)
    popup._asked("declaration", row, 1)
    qtbot.waitUntil(lambda: "part of the language" in popup.extra.text(), timeout=10000)
    assert popup.found.name == "total"


def test_enter_jumps_to_the_place_in_the_comparison(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    popup = look_up(qtbot, tab, "declaration", "total +=")
    popup.go()
    qtbot.waitUntil(lambda: tab.current_change().path == "hub.hpp", timeout=5000)
    qtbot.waitUntil(lambda: tab._active_render is None and window.idle(), timeout=5000)
    row = tab.diff.focus_row()
    assert "total" in tab.diff.right.lines[row].text
    assert not popup.isVisible()


def test_name_from_a_library(qtbot, window, repo):
    tab = show(qtbot, window, "hub.cpp")
    popup = look_up(qtbot, tab, "declaration", "puts")
    assert not popup.found.declarations
    assert "not declared in" in popup.message.text()


def test_ctrl_click_and_hover(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    editor = tab.diff.right
    row, column = spot(tab, "record")
    point = editor.viewport().mapFromGlobal(editor.word_area(row, column + 1).center())
    tab.tools._spot = (True, row, editor.word(row, column + 1))
    tab.tools._hover()
    qtbot.waitUntil(lambda: tab.tools.card is not None and tab.tools.card.isVisible(), timeout=8000)
    qtbot.mouseClick(editor.viewport(), LEFT, Qt.KeyboardModifier.ControlModifier, point)
    qtbot.waitUntil(lambda: answered(tab), timeout=10000)
    assert not tab.tools.card.isVisible()
    assert tab.tools.popup.found.name == "record"
    tab.tools.popup.close()


def test_shortcuts_reach_the_code(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    row, column = spot(tab, "total +=")
    editor = tab.diff.right
    cursor = editor.textCursor()
    cursor.setPosition(editor.document().findBlockByNumber(row).position() + column + 2)
    editor.setTextCursor(cursor)
    editor.setFocus()
    tab.tools.ask("usages")
    qtbot.waitUntil(lambda: answered(tab), timeout=10000)
    assert tab.tools.popup.found.name == "total"
    tab.tools.popup.close()
    # from another page the first press only brings the code back
    tab.tabs.setCurrentIndex(TAB_NOTES)
    tab.tools.ask("usages")
    assert tab.tabs.currentIndex() == TAB_COMPARE
    assert not tab.tools.popup.isVisible()


def test_files_without_names_say_so(qtbot, window):
    tab = show(qtbot, window, "notes.txt")
    assert not tab.diff.right.has_names
    tab.tools.ask("declaration")
    assert "only be looked up in code files" in tab.status_label.text()


def test_applying_closes_the_popup_first(qtbot, window, repo):
    tab = show(qtbot, window, "hub.cpp")
    popup = look_up(qtbot, tab, "usages", "record")
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: tab._applied and window.idle(), timeout=10000)
    assert not popup.isVisible()
    # names still work after the apply
    popup = look_up(qtbot, tab, "declaration", "record")
    assert popup.found.declarations
    popup.close()


def test_closing_the_patch_during_a_search(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    row, column = spot(tab, "record")
    tab.tools.look_up("usages", True, row, column + 1)
    window.close_tab(tab)
    qtbot.waitUntil(lambda: window.tab_count() == 0 and window.idle(), timeout=10000)
    qtbot.wait(50)


def test_bar_names_the_function(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    row, _ = spot(tab, "total +=")
    tab.diff.right.goto(row)
    bar = tab.diff.scope_bars[1]
    tab.diff.right.verticalScrollBar().setValue(row)
    qtbot.wait(30)
    names = [s.short for s in tab.diff.rendered.outlines[1]]
    assert names == ["record"]
    assert bar.isVisibleTo(tab.diff)


# review comments


def test_comments_are_written_copied_and_kept(qtbot, window, tmp_path, repo):
    tab = show(qtbot, window, "hub.cpp")
    row, _ = spot(tab, "total = 0;")
    assert not tab.remarks_button.isEnabled()
    tab.tools.write_remark(True, row)
    popup = tab.tools._remark_popup
    popup.editor.setPlainText("why this?")
    qtbot.keyClick(popup.editor, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert len(tab.tools.remarks) == 1
    remark = tab.tools.remarks[0]
    assert (remark.path, remark.line, remark.scope) == ("hub.cpp", 6, "Hub::record")
    assert row in tab.diff.right.remarks
    assert tab.copy_remarks_button.isVisible()
    tab.tools.copy_remarks()
    text = QApplication.clipboard().text()
    assert "`hub.cpp`, line 6, in `Hub::record`" in text
    assert "why this?" in text
    assert "total = 0;" in text
    # they are back after the patch was closed
    window.close_tab(tab)
    window.open_path(str(tmp_path / "sample.patch"))
    again = ready(qtbot, window)
    assert [r.text for r in again.tools.remarks] == ["why this?"]


def test_comment_on_several_lines_and_on_removed_code(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    editor = tab.diff.right
    first, _ = spot(tab, "if (force)")
    cursor = editor.textCursor()
    cursor.setPosition(editor.document().findBlockByNumber(first).position())
    cursor.setPosition(
        editor.document().findBlockByNumber(first + 1).position() + 3,
        cursor.MoveMode.KeepAnchor,
    )
    editor.setTextCursor(cursor)
    tab.tools.write_remark(True, first)
    tab.tools._remark_popup.editor.setPlainText("both")
    tab.tools._remark_popup.close()
    assert (tab.tools.remarks[0].line, tab.tools.remarks[0].last) == (5, 6)
    row, _ = spot(tab, "void Hub::record(int value) {", after=False)
    tab.tools.write_remark(False, row)
    tab.tools._remark_popup.editor.setPlainText("old one")
    tab.tools._remark_popup.close()
    old = next(r for r in tab.tools.remarks if not r.after)
    assert (old.line, old.where) == (3, "old line 3")


def test_escape_keeps_no_comment_and_delete_removes_one(qtbot, window):
    tab = show(qtbot, window, "hub.cpp")
    row, _ = spot(tab, "total = 0;")
    tab.tools.write_remark(True, row)
    qtbot.keyClicks(tab.tools._remark_popup.editor, "no")
    qtbot.keyClick(tab.tools._remark_popup.editor, Qt.Key.Key_Escape)
    assert not tab.tools.remarks
    tab.tools.write_remark(True, row)
    tab.tools._remark_popup.editor.setPlainText("yes")
    tab.tools._remark_popup.close()
    assert len(tab.tools.remarks) == 1
    tab.tools.write_remark(True, row)
    assert tab.tools._remark_popup.editor.toPlainText() == "yes"
    tab.tools._remark_popup._delete()
    assert not tab.tools.remarks
    assert not tab.diff.right.remarks


# comments the patch adds


def choose(monkeypatch, everything=True, seen=None):
    def accept(dialog):
        if seen is not None:
            seen.append((dialog.file_chip.text().strip(), dialog.patch_chip.text().strip()))
        (dialog.patch_chip if everything else dialog.file_chip).click()
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(CleanupDialog, "exec", accept)


def test_new_comments_leave_the_whole_patch_and_come_back(
    qtbot, window, tmp_path, repo, monkeypatch
):
    tab = show(qtbot, window, "hub.cpp")
    row, _ = spot(tab, "total = 0;")
    tab.tools.write_remark(True, row)
    tab.tools._remark_popup.editor.setPlainText("why?")
    tab.tools._remark_popup.close()
    tab.ack.setChecked(True)
    before = (tmp_path / "sample.patch").read_bytes()
    seen = []
    choose(monkeypatch, seen=seen)
    tab.remove_comments()
    qtbot.waitUntil(lambda: "Removed 2 comments" in tab.status_label.text(), timeout=10000)
    wait_idle(qtbot, window)
    assert "2" in seen[0][1]
    saved = (tmp_path / "sample.patch").read_bytes()
    assert b"newest value" not in saved
    assert b"always wins" not in saved
    assert b"// stores a value" in saved
    assert not tab.ack.isChecked()
    assert tab.current_change().path == "hub.cpp"
    # the review comment moved up with its line
    assert [(r.line, r.text) for r in tab.tools.remarks] == [(5, "why?")]
    assert tab.status.action.isVisible()
    qtbot.mouseClick(tab.status.action, LEFT)
    qtbot.waitUntil(lambda: "as it was before" in tab.status_label.text(), timeout=10000)
    wait_idle(qtbot, window)
    assert (tmp_path / "sample.patch").read_bytes() == before
    assert [r.line for r in tab.tools.remarks] == [6]
    assert not run(repo, "status", "--porcelain")


def test_no_new_comments_is_said_plainly(qtbot, window, monkeypatch):
    tab = show(qtbot, window, "hub.cpp")
    choose(monkeypatch)
    tab.remove_comments()
    qtbot.waitUntil(lambda: "Removed 2" in tab.status_label.text(), timeout=10000)
    wait_idle(qtbot, window)
    tab.remove_comments()
    qtbot.waitUntil(lambda: "adds no comments" in tab.status_label.text(), timeout=10000)


def test_cleanup_inside_a_zip_only_changes_this_patch(qtbot, tmp_path, repo, hub, monkeypatch):
    archive = tmp_path / "bundle.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("__README.html", "report")
        bundle.writestr("sample.patch", hub.data)
        bundle.writestr("changed-files/hub.cpp", NEW_SOURCE)
    store = Store(tmp_path / "prefs")
    store.remember(repo)
    window = MainWindow(store, str(archive))
    qtbot.addWidget(window)
    window.show()
    tab = ready(qtbot, window)
    wait_idle(qtbot, window)
    choose(monkeypatch)
    tab.remove_comments()
    qtbot.waitUntil(lambda: "Removed 2" in tab.status_label.text(), timeout=10000)
    with zipfile.ZipFile(archive) as bundle:
        assert bundle.read("__README.html") == b"report"
        assert b"newest value" not in bundle.read("sample.patch")
        assert b"newest value" not in bundle.read("changed-files/hub.cpp")


# messages for Claude


def test_patch_that_does_not_fit_offers_the_message(qtbot, tmp_path, repo, patch):
    (repo / "hello.cpp").write_bytes(b"int main() {\n    return 7;\n}\n")
    window = make_window(qtbot, tmp_path, repo, patch)
    qtbot.waitUntil(lambda: window.tab_count() == 1 and window.idle(), timeout=10000)
    tab = window.current_tab()
    tab.repos.setCurrentIndex(tab.repos.findData(str(repo)))
    tab.check()
    wait_idle(qtbot, window)
    assert tab.review is None
    assert tab.status.action.isVisible()
    assert tab.status.action.text().strip() == "Copy for Claude"
    qtbot.mouseClick(tab.status.action, LEFT)
    qtbot.waitUntil(lambda: "Copied a message" in tab.status_label.text(), timeout=10000)
    text = QApplication.clipboard().text()
    assert "does not fit my repository" in text
    assert "return 7;" in text
    # it can be copied again with the button
    QApplication.clipboard().clear()
    wait_idle(qtbot, window)
    tab.copy_for_agent()
    qtbot.waitUntil(lambda: "return 7;" in QApplication.clipboard().text(), timeout=10000)


def test_build_error_from_the_clipboard_is_filled_in(qtbot, window, repo, monkeypatch):
    tab = show(qtbot, window, "hub.cpp")
    QApplication.clipboard().setText(f"{repo}\\hub.cpp(6,9): error C2065: bad")
    filled = []

    def accept(dialog):
        filled.append(dialog.text())
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ProblemDialog, "exec", accept)
    tab.copy_for_agent()
    qtbot.waitUntil(lambda: "with the code at 1 place" in tab.status_label.text(), timeout=10000)
    assert "C2065" in filled[0]
    text = QApplication.clipboard().text()
    assert "## `hub.cpp` (changed by the patch)" in text
    assert "I have not applied it yet" in text


def test_nothing_is_copied_when_the_problem_is_cancelled(qtbot, window, monkeypatch):
    tab = show(qtbot, window, "hub.cpp")
    QApplication.clipboard().setText("shopping list")
    monkeypatch.setattr(ProblemDialog, "exec", lambda d: d.text() and QDialog.DialogCode.Accepted)
    tab.copy_for_agent()
    wait_idle(qtbot, window)
    assert QApplication.clipboard().text() == "shopping list"


def test_palette_follows_the_state(qtbot, tmp_path, repo, hub):
    report(tmp_path)
    window = make_window(qtbot, tmp_path, repo, hub)
    tab = ready(qtbot, window)
    wait_idle(qtbot, window)
    for button in (tab.declaration_button, tab.usages_button, tab.cleanup_button):
        assert button.isEnabled()
        assert button.toolTip()
        assert not button.icon().isNull()
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: tab._applied and window.idle(), timeout=10000)
    # an applied patch cannot be changed any more
    assert not tab.cleanup_button.isEnabled()
    assert tab.usages_button.isEnabled()
    assert tab.agent_button.isEnabled()
    assert KEYS["cleanup"] in tab.cleanup_button.toolTip()


def test_dialogs_fit_a_small_screen(qtbot, window):
    from patch2repo import cleanup

    tab = show(qtbot, window, "hub.cpp")
    items = cleanup.find(tab.review)
    dialog = dialogs.CleanupDialog(tab, items, tab._current)
    qtbot.addWidget(dialog)
    dialog.show()
    assert dialog.width() <= 900
    assert dialog.height() <= 640
    dialog.file_chip.click()
    assert sum(len(c) for c in dialog.chosen().values()) == 2
    for i in range(dialog.tree.topLevelItemCount()):
        dialog.tree.topLevelItem(i).setCheckState(0, Qt.CheckState.Unchecked)
    assert not dialog.chosen()
    assert not dialog.remove.isEnabled()
    assert dialog.mapToGlobal(QPoint(0, 0)) is not None
