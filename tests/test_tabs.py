"""Several patches in tabs: bundles, batch apply and commit, and the commit flow."""

import json
import subprocess
import time
import zipfile
from types import SimpleNamespace

import pytest
from conftest import run
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialogButtonBox, QLabel, QMessageBox, QPushButton
from test_ui import make_window, ready

from patch2repo import cancel
from patch2repo.engine import Engine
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
    assert "Not committed yet" in window.current_tab().status_label.text()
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


def add_remotes(two, folder):
    for repo in (two.alpha, two.beta):
        bare = folder / f"{repo.name}.git"
        subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
        run(repo, "remote", "add", "origin", str(bare))
        branch = run(repo, "symbolic-ref", "--short", "HEAD").decode().strip()
        run(repo, "push", "-q", "-u", "origin", branch)


def is_pushed(repo) -> bool:
    clean = not run(repo, "status", "--porcelain", "--untracked-files=no").strip()
    return clean and run(repo, "rev-parse", "HEAD") == run(repo, "rev-parse", "@{u}")


def test_each_patch_of_a_bundle_is_committed_and_pushed(qtbot, tmp_path, two):
    add_remotes(two, tmp_path)
    window = open_window(qtbot, two.store, two.archive)
    for key in ("commit_after_apply", "push_after_commit", "close_after_apply"):
        window.set_option(key, True)
    tabs = all_ready(qtbot, window, 2)
    for tab in tabs:
        window.select_tab(tab)
        tab.ack.setChecked(True)
        assert tab.apply_button.text().strip() == "Apply, commit and push"
        window.primary()
        qtbot.waitUntil(lambda t=tab: t not in window.tabs(), timeout=15000)
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=15000)
    assert head_message(two.alpha) == "Return two in alpha"
    assert head_message(two.beta) == "Return two in beta"
    assert is_pushed(two.alpha)
    assert is_pushed(two.beta)


def series(tmp_path, place):
    """Three patches for one repository, all made against the same commit."""
    lines = [f"line {i}\n" for i in range(60)]
    app = new_repo(tmp_path, "app", "".join(lines))
    bundle = tmp_path / "series.zip"
    names = [f"{i}-app.patch" for i in range(1, 4)]
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr(REPORT_NAME, report_html([(name, f"Part {name[0]}") for name in names]))
        for i, name in enumerate(names):
            changed = lines[:]
            changed[place(i)] = f"changed {i}\nadded {i}\n"
            archive.writestr(name, diff(app, {"main.cpp": "".join(changed)}))
    store = Store(tmp_path / "prefs")
    store.remember(app)
    for key in ("commit_after_apply", "close_after_apply"):
        store.set(key, True)
    return app, store, bundle


@pytest.mark.parametrize("wait", [True, False])
def test_patches_for_one_repository_go_through_one_by_one(qtbot, tmp_path, wait):
    (tmp_path / "no-hooks").mkdir()
    app, store, bundle = series(tmp_path, lambda i: 5 + 20 * i)
    window = open_window(qtbot, store, bundle)
    tabs = all_ready(qtbot, window, 3)
    for tab in tabs:
        tab.ack.setChecked(True)
    for tab in tabs:
        window.select_tab(tab)
        assert tab.ack.isChecked()
        window.primary()
        if wait:
            qtbot.waitUntil(lambda t=tab: t not in window.tabs(), timeout=15000)
            qtbot.waitUntil(window.idle, timeout=15000)
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=20000)
    subjects = run(app, "log", "-3", "--format=%s").decode().split("\n")
    assert subjects[:3] == ["Part 3", "Part 2", "Part 1"]
    text = (app / "main.cpp").read_text()
    assert all(f"changed {i}\n" in text for i in range(3))
    assert not run(app, "status", "--porcelain", "--untracked-files=no").strip()


def test_patches_for_the_same_line_say_why_they_stop(qtbot, tmp_path):
    (tmp_path / "no-hooks").mkdir()
    app, store, bundle = series(tmp_path, lambda i: 5)
    window = open_window(qtbot, store, bundle)
    first, second, _ = all_ready(qtbot, window, 3)
    first.ack.setChecked(True)
    window.select_tab(first)
    window.primary()
    qtbot.waitUntil(lambda: first not in window.tabs() and window.idle(), timeout=15000)
    assert "the lines it changes in main.cpp are different now" in second.status_label.text()
    assert not second.apply_button.isEnabled()


def test_edit_from_outside_needs_a_new_review(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    tab.ack.setChecked(True)
    with (repo / "hello.cpp").open("ab") as stream:
        stream.write(b"// edited elsewhere\n")
    window.primary()
    qtbot.waitUntil(
        lambda: window.idle() and "review it again" in tab.status_label.text(), timeout=15000
    )
    assert b"return 1" in (repo / "hello.cpp").read_bytes()
    assert not tab.ack.isChecked()
    tab.ack.setChecked(True)
    window.primary()
    qtbot.waitUntil(lambda: tab.stage == "applied" and window.idle(), timeout=15000)
    assert b"// edited elsewhere" in (repo / "hello.cpp").read_bytes()


@pytest.fixture
def endless_scan(monkeypatch):
    """Repository scans that only end when they are cancelled."""
    ended = []

    def detect(self, folders, patch):
        try:
            while True:
                cancel.check()
                time.sleep(0.01)
        except cancel.Cancelled:
            ended.append(patch.name)
            raise

    monkeypatch.setattr(Engine, "detect", detect)
    return ended


def test_tab_and_window_close_during_a_scan(qtbot, two, endless_scan):
    window = open_window(qtbot, two.store, two.archive)
    qtbot.waitUntil(
        lambda: window.tab_count() == 2 and all(t._job for t in window.tabs()), timeout=10000
    )
    first, second = window.tabs()
    started = time.monotonic()
    assert window.close_tab(first)
    assert time.monotonic() - started < 0.5
    assert window.tabs() == [second]
    qtbot.waitUntil(lambda: endless_scan == ["02-beta.patch"] and not window._retired)
    assert second._job is not None
    assert window.close()
    assert not window.isVisible()
    assert endless_scan == ["02-beta.patch", "01-alpha.patch"]


def test_window_closes_while_a_file_is_read(qtbot, two, monkeypatch):
    def expand(path):
        while True:
            cancel.check()
            time.sleep(0.01)

    monkeypatch.setattr("patch2repo.window.expand", expand)
    window = open_window(qtbot, two.store, two.archive)
    qtbot.waitUntil(lambda: window._loader is not None and window._job is None)
    assert window.close()
    assert not window.isVisible()


def test_queued_apply_keeps_the_window_open(qtbot, two, monkeypatch):
    window = open_window(qtbot, two.store, two.archive)
    first, second = all_ready(qtbot, window, 2)
    window.set_checks_updates(first.target(), False)
    monkeypatch.setattr(window, "may_start", lambda *args: False)
    first.ack.setChecked(True)
    first.apply()
    assert first.queued_write()
    assert not window.close()
    assert "Still writing" in first.status_label.text()
    assert window.close_tab(first)
    assert window.close()


def test_applied_bundle_can_be_reopened_and_committed(qtbot, tmp_path, two):
    add_remotes(two, tmp_path)
    window = open_window(qtbot, two.store, two.archive)
    window.set_option("close_after_apply", True)
    for tab in all_ready(qtbot, window, 2):
        tab.ack.setChecked(True)
    window.apply_all()
    qtbot.waitUntil(lambda: window.idle() and all(t._applied for t in window.tabs()), timeout=15000)
    assert window.isVisible()
    assert window.tab_count() == 2
    window.close()

    again = open_window(qtbot, two.store, two.archive)
    qtbot.waitUntil(
        lambda: again.tab_count() == 2 and all(t.can_commit() for t in again.tabs()), timeout=15000
    )
    assert "not committed yet" in again.current_tab().status_label.text()
    again.set_option("push_after_commit", True)
    assert again.current_tab().apply_button.text().strip() == "Commit and push"
    assert "2" in again.commit_all_button.text()
    again.next_batch_step()
    qtbot.waitUntil(lambda: not again.isVisible(), timeout=15000)
    assert is_pushed(two.alpha)
    assert is_pushed(two.beta)
    assert head_message(two.beta) == "Return two in beta"


def commit_elsewhere(repo, message="In another program"):
    run(repo, "commit", "-qam", message)


def applied_bundle(qtbot, tmp_path, two, close=True):
    add_remotes(two, tmp_path)
    window = open_window(qtbot, two.store, two.archive)
    window.set_option("close_after_apply", close)
    for tab in all_ready(qtbot, window, 2):
        tab.ack.setChecked(True)
    window.apply_all()
    qtbot.waitUntil(lambda: window.idle() and all(t._applied for t in window.tabs()), timeout=15000)
    return window, *window.tabs()


def test_commits_from_another_program_can_be_pushed(qtbot, tmp_path, two):
    window, beta, alpha = applied_bundle(qtbot, tmp_path, two)
    commit_elsewhere(two.beta)
    qtbot.waitUntil(lambda: beta.stage == "committed" and window.idle(), timeout=10000)
    assert alpha.stage == "applied"
    assert window.tabs() == [beta, alpha]
    window.select_tab(beta)
    assert beta.apply_button.text().strip() == "Push"
    assert "In another program" in beta.status_label.text()
    window.primary()
    qtbot.waitUntil(lambda: window.tabs() == [alpha] and window.idle(), timeout=15000)
    assert is_pushed(two.beta)
    commit_elsewhere(two.alpha)
    qtbot.waitUntil(alpha.can_push, timeout=10000)
    window.primary()
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=15000)
    assert is_pushed(two.alpha)


def test_push_all_after_commits_elsewhere(qtbot, tmp_path, two):
    window, *tabs = applied_bundle(qtbot, tmp_path, two)
    assert not window.push_all_button.isVisible()
    commit_elsewhere(two.alpha)
    commit_elsewhere(two.beta)
    qtbot.waitUntil(lambda: all(t.can_push() for t in tabs) and window.idle(), timeout=10000)
    assert window.push_all_button.isVisible()
    assert "2" in window.push_all_button.text()
    assert not window.commit_all_button.isVisible()
    window.next_batch_step()
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=15000)
    assert is_pushed(two.alpha)
    assert is_pushed(two.beta)


def test_push_all_continues_after_a_failed_push(qtbot, tmp_path, two):
    window, beta, alpha = applied_bundle(qtbot, tmp_path, two)
    window.commit_all()
    qtbot.waitUntil(
        lambda: window._batch is None and window.idle() and beta.can_push() and alpha.can_push(),
        timeout=15000,
    )
    assert "Click Push all" in window.current_tab().status_label.text()
    run(two.beta, "remote", "set-url", "origin", str(tmp_path / "gone.git"))
    window.push_all()
    qtbot.waitUntil(lambda: window._batch is None and window.idle(), timeout=15000)
    assert window.tabs() == [beta]
    assert is_pushed(two.alpha)
    assert "push failed" in beta.status_label.text()
    assert beta.can_push()


def test_commit_here_leaves_the_tab_open_for_the_push(qtbot, tmp_path, two):
    window, beta, _ = applied_bundle(qtbot, tmp_path, two)
    window.select_tab(beta)
    window.primary()
    qtbot.waitUntil(lambda: beta.stage == "committed" and window.idle(), timeout=10000)
    qtbot.wait(50)
    assert beta in window.tabs()
    assert beta.apply_button.text().strip() == "Push"
    run(two.beta, "push", "-q")
    qtbot.waitUntil(lambda: beta not in window.tabs(), timeout=10000)
    assert window.isVisible()


def test_other_history_changes_are_not_taken_for_the_commit(qtbot, tmp_path, two):
    window, beta, _ = applied_bundle(qtbot, tmp_path, two)
    (two.beta / "notes.txt").write_text("note")
    run(two.beta, "add", "notes.txt")
    run(two.beta, "commit", "-qm", "Unrelated", "--", "notes.txt")
    qtbot.waitUntil(lambda: beta._ahead == 1 and window.idle(), timeout=10000)
    assert beta.stage == "applied"
    assert beta.can_commit()
    assert not beta.can_push()
    run(two.beta, "checkout", "--", "main.cpp")
    run(two.beta, "commit", "-q", "--allow-empty", "-m", "Empty")
    qtbot.waitUntil(lambda: beta._ahead == 2 and window.idle(), timeout=10000)
    assert beta.stage == "applied"


def test_push_refuses_another_branch(qtbot, tmp_path, two):
    window, beta, _ = applied_bundle(qtbot, tmp_path, two)
    commit_elsewhere(two.beta)
    qtbot.waitUntil(beta.can_push, timeout=10000)
    run(two.beta, "checkout", "-qb", "other")
    window.select_tab(beta)
    window.primary()
    qtbot.waitUntil(lambda: window.idle() and "is on other now" in beta.status_label.text())
    run(two.beta, "checkout", "-q", "-")
    window.primary()
    qtbot.waitUntil(lambda: beta not in window.tabs(), timeout=15000)
    assert is_pushed(two.beta)


def test_reopened_bundle_offers_the_missing_push(qtbot, tmp_path, two):
    window, *_ = applied_bundle(qtbot, tmp_path, two)
    window.close()
    commit_elsewhere(two.alpha)
    commit_elsewhere(two.beta)
    run(two.beta, "push", "-q")
    again = open_window(qtbot, two.store, two.archive)
    qtbot.waitUntil(
        lambda: again.tab_count() == 2 and again.idle() and any(t.can_push() for t in again.tabs()),
        timeout=15000,
    )
    beta, alpha = again.tabs()
    assert "committed and pushed" in beta.status_label.text()
    assert "not pushed yet" in alpha.status_label.text()
    again.select_tab(alpha)
    again.primary()
    qtbot.waitUntil(lambda: alpha not in again.tabs(), timeout=15000)
    assert is_pushed(two.alpha)


def test_only_apply_in_repositories_committed_elsewhere(qtbot, tmp_path, two):
    add_remotes(two, tmp_path)
    window = open_window(qtbot, two.store, two.archive)
    for key in ("commit_after_apply", "push_after_commit", "close_after_apply"):
        window.set_option(key, True)
    beta, alpha = all_ready(qtbot, window, 2)
    window.select_tab(beta)
    window._update_repo_actions()
    assert "beta" in window._elsewhere_action.text()
    window._elsewhere_action.trigger()
    assert beta.apply_button.text().strip() == "Apply patch"
    assert alpha.apply_button.text().strip() == "Apply, commit and push"
    for tab in (beta, alpha):
        tab.ack.setChecked(True)
    window.apply_all()
    qtbot.waitUntil(lambda: window._batch is None and window.tabs() == [beta], timeout=15000)
    qtbot.waitUntil(window.idle, timeout=10000)
    assert is_pushed(two.alpha)
    assert beta.stage == "applied"
    assert beta.apply_button.text().strip() == "Applied"
    assert not beta.apply_button.isEnabled()
    window.primary()
    window.commit_all()
    qtbot.wait(50)
    assert beta.stage == "applied"
    commit_elsewhere(two.beta)
    run(two.beta, "push", "-q")
    qtbot.waitUntil(lambda: not window.isVisible(), timeout=10000)
    assert head_message(two.beta) == "In another program"


def test_repositories_committed_elsewhere_are_kept_in_settings(qtbot, two):
    from patch2repo.dialogs import SettingsDialog

    window = open_window(qtbot, two.store)
    qtbot.waitUntil(window.idle)
    dialog = SettingsDialog(window, "Repositories")
    qtbot.addWidget(dialog)
    rows = [dialog.repo_list.topLevelItem(i) for i in range(dialog.repo_list.topLevelItemCount())]
    row = next(item for item in rows if item.text(0) == str(two.alpha))
    assert row.checkState(1) == Qt.CheckState.Checked
    row.setCheckState(1, Qt.CheckState.Unchecked)
    row.setCheckState(2, Qt.CheckState.Checked)
    assert dialog.values()["commit_elsewhere"] == [str(two.alpha)]
    assert dialog.values()["skip_update_check"] == [str(two.alpha)]
    window.set_checks_updates(two.alpha, False)
    window.set_commits_elsewhere(two.alpha, True)
    window.set_commits_elsewhere(two.beta, True)
    assert open_window(qtbot, two.store).commits_elsewhere(two.alpha)
    window._forget_repos([str(two.alpha)])
    assert not window.commits_elsewhere(two.alpha)
    assert two.store.get("commit_elsewhere") == [str(two.beta)]
    assert window.checks_updates(two.alpha)
    assert two.store.get("skip_update_check") == []


def test_committed_patch_is_not_offered_again(qtbot, tmp_path, repo, patch):
    (repo / "hello.cpp").write_text("int main() {\n    return 2;\n}\n")
    run(repo, "commit", "-qam", "Return two")
    (repo / "hello.cpp").write_text("int main() {\n    return 2;\n}\n// later edit\n")
    window = make_window(qtbot, tmp_path, repo, patch)
    qtbot.waitUntil(
        lambda: (
            window.tab_count() == 1
            and window.idle()
            and "Already applied and committed" in window.current_tab().status_label.text()
        ),
        timeout=10000,
    )
    assert not window.current_tab().can_commit()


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
        return SimpleNamespace(
            job_scope=lambda: scope,
            looks_at=lambda root: False,
            waits_before=lambda other: False,
        )

    root = str(tmp_path)
    for others, kind, target, allowed in (
        ([tab(("read", root))], "write", root, False),
        ([tab(("read", str(tmp_path / "x")))], "write", root, True),
        ([tab(("scan", ""))], "write", root, False),
        ([tab(("write", root))], "write", root, False),
        ([tab(("write", str(tmp_path / "x")))], "write", root, True),
        ([tab(("write", root))], "scan", "", False),
        ([tab(("write", root))], "read", root, False),
        ([tab(("write", str(tmp_path / "x")))], "read", root, True),
        ([tab(("write", root))], "local", "", True),
        ([tab(None)], "write", root, True),
        ([tab(("check", root))], "write", root, True),
        ([tab(("write", root))], "check", root, False),
    ):
        host = SimpleNamespace(_job=None, _retired={}, tabs=lambda others=others: others)
        assert MainWindow.may_start(host, object(), kind, target) is allowed
    ending = SimpleNamespace(_job=None, _retired={1: ("read", root)}, tabs=lambda: [])
    assert not MainWindow.may_start(ending, object(), "write", root)
    assert MainWindow.may_start(ending, object(), "read", root)
    busy = SimpleNamespace(_job=object(), tabs=lambda: [])
    assert not MainWindow.may_start(busy, object(), "read", root)


def test_a_later_patch_waits_from_its_first_step(tmp_path):
    root = str(tmp_path)
    earlier = SimpleNamespace(
        job_scope=lambda: None,
        looks_at=lambda _: False,
        waits_before=lambda other: True,
        target=lambda: root,
    )
    host = SimpleNamespace(_job=None, _retired={}, tabs=lambda: [earlier])
    committing, checking = SimpleNamespace(_doing="commit"), SimpleNamespace(_doing="")
    assert not MainWindow.may_start(host, committing, "read", root)
    assert not MainWindow.may_start(host, committing, "write", root)
    assert MainWindow.may_start(host, checking, "read", root)
    assert MainWindow.may_start(host, committing, "read", str(tmp_path / "x"))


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
    assert any(b.text().strip() == "Open folder" for b in settings.findChildren(QPushButton))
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
