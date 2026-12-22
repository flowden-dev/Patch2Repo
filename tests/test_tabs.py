"""Several patches in tabs: bundles, batch apply and commit, and the commit flow."""

import json
import subprocess
import zipfile
from types import SimpleNamespace

import pytest
from conftest import run
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialogButtonBox, QLabel, QMessageBox, QPushButton
from test_ui import make_window, ready

from patch2repo.notes import REPORT_NAME
from patch2repo.patch import Patch
from patch2repo.storage import Store
from patch2repo.window import TAB_COMMIT, MainWindow


def new_repo(folder, name, text):
    repo = folder / name
    repo.mkdir()
    run(repo, "init", "-q")
    for key, value in (
        ("commit.gpgSign", "false"),
        ("core.autocrlf", "false"),
        ("user.name", "Test"),
        ("user.email", "test@example.invalid"),
        ("core.hooksPath", str(folder / "no-hooks")),
    ):
        run(repo, "config", key, value)
    (repo / "main.cpp").write_text(text)
    (repo / "util.cpp").write_text("int util() {\n    return 0;\n}\n")
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "base")
    return repo


def diff(repo, edits: dict[str, str]) -> bytes:
    for path, text in edits.items():
        (repo / path).write_text(text)
    run(repo, "add", "-N", ".")
    raw = run(repo, "diff", "--binary", "HEAD")
    run(repo, "reset", "-q")
    run(repo, "checkout", "--", ".")
    run(repo, "clean", "-fdq")
    return raw


def report_html(commits):
    data = {"title": "Bundle", "commits": [{"patch": p, "message": m} for p, m in commits]}
    text = json.dumps(data).replace("<", "\\u003c")
    return f'<script type="application/json" id="report-data">{text}</script>'


@pytest.fixture
def two(tmp_path):
    (tmp_path / "no-hooks").mkdir()
    alpha = new_repo(tmp_path, "alpha", "// alpha\nint main() {\n    return 1;\n}\n")
    beta = new_repo(tmp_path, "beta", "// beta\nint main() {\n    return 1;\n}\n")
    patches = {
        "01-alpha.patch": diff(alpha, {"main.cpp": "// alpha\nint main() {\n    return 2;\n}\n"}),
        "02-beta.patch": diff(beta, {"main.cpp": "// beta\nint main() {\n    return 2;\n}\n"}),
    }
    archive = tmp_path / "bundle.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr(
            REPORT_NAME,
            report_html(
                [("02-beta.patch", "Return two in beta"), ("01-alpha.patch", "Return two in alpha")]
            ),
        )
        for name, data in patches.items():
            bundle.writestr(name, data)
        bundle.writestr("changed-files/alpha/main.cpp", "ignored")
    store = Store(tmp_path / "prefs")
    store.remember(alpha)
    store.remember(beta)
    return SimpleNamespace(alpha=alpha, beta=beta, archive=archive, store=store)


def open_window(qtbot, store, *paths):
    window = MainWindow(store, [str(p) for p in paths])
    qtbot.addWidget(window)
    window.show()
    return window


def all_ready(qtbot, window, count):
    qtbot.waitUntil(
        lambda: (
            window.idle()
            and window.tab_count() == count
            and all(t.review is not None and t.diff.rendered.left for t in window.tabs())
        ),
        timeout=15000,
    )
    return window.tabs()


def head_message(repo) -> str:
    return run(repo, "log", "-1", "--format=%B").decode().strip()


def test_zip_bundle_opens_one_tab_per_patch_in_report_order(qtbot, two):
    window = open_window(qtbot, two.store, two.archive)
    tabs = all_ready(qtbot, window, 2)
    assert [t.title() for t in tabs] == ["02-beta.patch", "01-alpha.patch"]
    assert [t.review.repo.root for t in tabs] == [two.beta, two.alpha]
    assert tabs[0].commit_panel.message() == "Return two in beta"
    assert tabs[0].origin.text() == "from bundle.zip"
    assert window.apply_all_button.isVisible() and not window.apply_all_button.isEnabled()


def test_apply_then_commit_with_ctrl_enter(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    tab.commit_panel.editor.setPlainText("Return two\n\nThe sample now returns 2.")
    tab.ack.setChecked(True)
    window.primary()
    qtbot.waitUntil(lambda: tab._applied and tab.idle(), timeout=10000)
    assert tab.apply_button.text().strip() == "Commit"
    assert tab.apply_button.isEnabled()
    window.primary()
    qtbot.waitUntil(lambda: tab.stage == "committed" and tab.idle(), timeout=10000)
    assert head_message(repo) == "Return two\n\nThe sample now returns 2."
    assert not run(repo, "status", "--porcelain")
    assert tab.apply_button.text().strip() == "Committed"
    assert not tab.apply_button.isEnabled()
    assert tab.commit_panel.editor.isReadOnly()
    assert "Committed" in tab.status_label.text()


def test_commit_without_message_asks_for_one(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    tab.commit_panel.editor.setPlainText("")
    tab.ack.setChecked(True)
    tab.apply(chain=True)
    qtbot.waitUntil(lambda: tab._applied and tab.idle(), timeout=10000)
    assert tab.stage == "applied"
    assert tab.tabs.currentIndex() == TAB_COMMIT
    assert "commit message" in tab.status_label.text()
    assert head_message(repo) == "base"


def test_apply_commit_and_push_in_one_step(qtbot, tmp_path, repo, patch):
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    run(repo, "remote", "add", "origin", str(bare))
    branch = run(repo, "symbolic-ref", "--short", "HEAD").decode().strip()
    run(repo, "push", "-q", "-u", "origin", branch)
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    window.set_option("commit_after_apply", True)
    window.set_option("push_after_commit", True)
    tab.commit_panel.editor.setPlainText("Return two")
    assert tab.apply_button.text().strip() == "Apply, commit and push"
    tab.ack.setChecked(True)
    window.primary()
    qtbot.waitUntil(lambda: tab.stage == "pushed" and tab.idle(), timeout=15000)
    remote = subprocess.run(
        ["git", "--git-dir", str(bare), "log", "-1", "--format=%s", branch],
        capture_output=True,
        check=True,
    )
    assert remote.stdout.decode().strip() == "Return two"
    assert "Pushed" in tab.status_label.text()


def test_apply_all_then_commit_all_across_repositories(qtbot, two):
    window = open_window(qtbot, two.store, two.archive)
    tabs = all_ready(qtbot, window, 2)
    for tab in tabs:
        tab.ack.setChecked(True)
    assert window.apply_all_button.isEnabled()
    assert "2" in window.apply_all_button.text()
    window.next_batch_step()
    qtbot.waitUntil(lambda: all(t._applied for t in tabs) and window.idle(), timeout=15000)
    assert window._batch is None
    assert window.commit_all_button.isEnabled()
    window.next_batch_step()
    qtbot.waitUntil(
        lambda: all(t.stage == "committed" for t in tabs) and window.idle(), timeout=15000
    )
    assert head_message(two.alpha) == "Return two in alpha"
    assert head_message(two.beta) == "Return two in beta"
    assert "Committed 2 patches" in window.current_tab().status_label.text()


def test_batch_with_commit_after_apply_closes_finished_tabs(qtbot, two):
    window = open_window(qtbot, two.store, two.archive)
    tabs = all_ready(qtbot, window, 2)
    window.set_option("commit_after_apply", True)
    window.set_option("close_after_apply", True)
    for tab in tabs:
        tab.ack.setChecked(True)
    window.apply_all()
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=15000)
    assert head_message(two.alpha) == "Return two in alpha"
    assert head_message(two.beta) == "Return two in beta"


def test_other_tab_on_same_repository_keeps_its_review(qtbot, tmp_path, repo):
    (repo / "util.cpp").write_text("int util() {\n    return 0;\n}\n")
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "util")
    first = diff(repo, {"hello.cpp": "int main() {\n    return 2;\n}\n"})
    second = diff(repo, {"util.cpp": "int util() {\n    return 5;\n}\n"})
    (tmp_path / "second.patch").write_bytes(second)
    window = make_window(
        qtbot, tmp_path, repo, Patch.parse(first, "first.patch"), name="first.patch"
    )
    ready(qtbot, window)
    window.open_path(str(tmp_path / "second.patch"))
    one, two_tab = all_ready(qtbot, window, 2)
    two_tab.ack.setChecked(True)
    reviewed = set(two_tab._reviewed)
    one.ack.setChecked(True)
    one.apply()
    qtbot.waitUntil(lambda: one._applied and window.idle(), timeout=10000)
    assert two_tab.review is not None
    assert two_tab.ack.isChecked()
    assert two_tab._reviewed == reviewed
    assert "review marks are kept" in two_tab.status_label.text()
    two_tab.apply()
    qtbot.waitUntil(lambda: two_tab._applied and window.idle(), timeout=10000)
    assert b"return 5" in (repo / "util.cpp").read_bytes()


def test_dependent_patch_becomes_reviewable_after_the_first(qtbot, tmp_path, repo):
    first = diff(repo, {"hello.cpp": "int main() {\n    return 2;\n}\n"})
    (repo / "hello.cpp").write_text("int main() {\n    return 2;\n}\n")
    run(repo, "add", "hello.cpp")
    (repo / "hello.cpp").write_text("int main() {\n    return 3;\n}\n")
    second = run(repo, "diff", "--binary")
    run(repo, "reset", "-q")
    run(repo, "checkout", "--", "hello.cpp")
    folder = tmp_path / "parts"
    folder.mkdir()
    (folder / "01-first.patch").write_bytes(first)
    (folder / "02-second.patch").write_bytes(second)
    store = Store(tmp_path / "prefs")
    store.remember(repo)
    window = open_window(qtbot, store, folder)
    qtbot.waitUntil(lambda: window.idle() and window.tab_count() == 2, timeout=15000)
    one, two_tab = window.tabs()
    assert one.review is not None
    assert two_tab.review is None
    assert "01-first.patch first" in two_tab.status_label.text()
    one.ack.setChecked(True)
    one.apply()
    qtbot.waitUntil(
        lambda: one._applied and window.idle() and two_tab.review is not None, timeout=15000
    )
    assert two_tab.review.repo.root == repo


def test_f8_continues_into_the_next_patch(qtbot, two):
    window = open_window(qtbot, two.store, two.archive)
    first, second = all_ready(qtbot, window, 2)
    second._reviewed.clear()
    window.select_tab(first)
    assert first.all_reviewed()
    first._step_change(1)
    assert window.current_tab() is second
    assert "02-beta.patch is reviewed" in second.status_label.text()


def test_close_tab_and_drafts_ask_first(qtbot, two, monkeypatch):
    window = open_window(qtbot, two.store, two.archive)
    first, second = all_ready(qtbot, window, 2)
    first._edit_draft()
    first.source_view.setPlainText(first.source_view.toPlainText() + "\n")
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Cancel)
    assert not window.close_tab(first)
    assert window.tab_count() == 2
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Discard)
    assert window.close_tab(first)
    assert window.tabs() == [second]


def test_writes_wait_for_other_jobs_on_the_same_repository(tmp_path):
    def tab(scope):
        return SimpleNamespace(job_scope=lambda: scope)

    root = str(tmp_path)
    for others, kind, target, allowed in (
        ([tab(("read", root))], "write", root, False),
        ([tab(("read", str(tmp_path / "x")))], "write", root, True),
        ([tab(("scan", ""))], "write", root, False),
        ([tab(("write", root))], "scan", "", False),
        ([tab(("write", root))], "read", root, False),
        ([tab(("write", str(tmp_path / "x")))], "read", root, True),
        ([tab(("write", root))], "local", "", True),
        ([tab(None)], "write", root, True),
    ):
        host = SimpleNamespace(_job=None, tabs=lambda others=others: others)
        assert MainWindow.may_start(host, object(), kind, target) is allowed
    busy = SimpleNamespace(_job=object(), tabs=lambda: [])
    assert not MainWindow.may_start(busy, object(), "read", root)


def test_about_and_shortcuts_need_no_close_button(qtbot, tmp_path, repo, patch):
    from patch2repo.dialogs import AboutDialog, SettingsDialog, ShortcutsDialog

    window = make_window(qtbot, tmp_path, repo, patch)
    ready(qtbot, window)
    about = AboutDialog(window)
    qtbot.addWidget(about)
    assert about.windowTitle() == "About"
    labels = [b.text().strip() for b in about.findChildren(QPushButton)]
    assert labels == ["GitHub"]
    assert not any("Review a Git patch" in label.text() for label in about.findChildren(QLabel))
    shortcuts = ShortcutsDialog(window, window.shortcut_steps(), window.shortcut_columns())
    qtbot.addWidget(shortcuts)
    assert not shortcuts.findChildren(QDialogButtonBox)
    settings = SettingsDialog(window, "System")
    qtbot.addWidget(settings)
    assert settings.pages.count() == 4
    assert settings.pages.tabText(settings.pages.currentIndex()) == "System"
    assert any(b.text().strip() == "Open data folder" for b in settings.findChildren(QPushButton))
    menu = [a.text() for a in window.menu_button.menu().actions()]
    assert "About" in menu
    assert not any("Patch to Repo" in text for text in menu)


def test_review_shortcut_targets_the_visible_patch(qtbot, two):
    from PySide6.QtCore import Qt

    window = open_window(qtbot, two.store, two.archive)
    first, second = all_ready(qtbot, window, 2)
    window.activateWindow()
    qtbot.waitUntil(window.isActiveWindow)
    window.select_tab(second)
    qtbot.keyClick(window, Qt.Key.Key_R, Qt.KeyboardModifier.AltModifier)
    assert second.ack.isChecked()
    assert not first.ack.isChecked()
    qtbot.keyClick(window, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    qtbot.waitUntil(lambda: second._applied and window.idle(), timeout=10000)
    assert not first._applied
    assert not second.repos.isEnabled()
    assert not second.detect_button.isEnabled()
    assert not second.check_button.isEnabled()


def test_new_request_keeps_the_window_maximized(qtbot, tmp_path):
    window = MainWindow(Store(tmp_path / "prefs"))
    qtbot.addWidget(window)
    window.showMaximized()
    qtbot.waitUntil(lambda: window.idle() and window.engine is not None, timeout=10000)
    assert window.isMaximized()
    window.showMinimized()
    window.bring_to_front()
    assert not window.isMinimized()
    assert window.windowState() & Qt.WindowState.WindowMaximized


def test_edit_the_result_and_save_it_into_the_patch(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    tab.ack.setChecked(True)
    qtbot.keyClick(window, Qt.Key.Key_F2)
    assert tab._editing is not None
    assert tab.compare_stack.currentIndex() == 1
    assert not tab.apply_button.isEnabled()
    assert "return 2" in tab.result_editor.toPlainText()
    tab.result_editor.setPlainText(tab.result_editor.toPlainText().replace("return 2", "return 9"))
    qtbot.keyClick(window, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
    qtbot.waitUntil(lambda: tab._editing is None and window.idle(), timeout=10000)
    saved = (tmp_path / "sample.patch").read_bytes()
    assert b"+    return 9;" in saved
    assert tab.patch.data == saved
    assert "return 9" in tab.diff.right.toPlainText()
    assert tab._reviewed == {0}
    assert not tab.ack.isChecked()
    assert [p.read_bytes() for p in (window.store.folder / "patch-edits").iterdir()] == [patch.data]
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: tab._applied and window.idle(), timeout=10000)
    assert b"return 9" in (repo / "hello.cpp").read_bytes()


def test_cancel_and_close_ask_before_dropping_an_edit(qtbot, tmp_path, repo, patch, monkeypatch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    tab.edit_result()
    tab.result_editor.insertPlainText("// typed\n")
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Cancel)
    tab.cancel_edit()
    assert tab._editing is not None
    assert not window.close_tab(tab)
    monkeypatch.setattr(QMessageBox, "question", lambda *a: QMessageBox.StandardButton.Discard)
    tab.cancel_edit()
    assert tab._editing is None
    assert tab.compare_stack.currentIndex() == 0
    assert (tmp_path / "sample.patch").read_bytes() == patch.data
    tab.edit_result()
    tab.save_edit()
    assert tab._editing is None
    assert "Nothing changed" in tab.status_label.text()
