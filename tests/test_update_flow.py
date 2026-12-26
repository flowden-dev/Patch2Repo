"""Applying patches to repositories that other people push to, through the real window."""

import subprocess
import threading
import time

import pytest
from conftest import run
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QPushButton

from patch2repo import cancel
from patch2repo.dialogs import UpdateDialog
from patch2repo.review import TAB_LOG
from patch2repo.storage import Store
from patch2repo.updates import Incoming, UpdateState, check
from patch2repo.window import MainWindow

LINES = [f"line {i}\n" for i in range(60)]
CHAIN = ("commit_after_apply", "push_after_commit")


def text(changes):
    lines = LINES[:]
    for index, value in changes.items():
        lines[index] = f"{value}\n"
    return "".join(lines)


class Team:
    """One repository of the user, its server and a teammate who pushes to it."""

    def __init__(self, folder, name="app"):
        self.repo, self.server, self.mate = (
            folder / name,
            folder / f"{name}.git",
            folder / f"{name}-mate",
        )
        self.repo.mkdir()
        run(self.repo, "init", "-q", "-b", "main")
        self._configure(self.repo, folder)
        for file in ("main.txt", "other.txt"):
            (self.repo / file).write_text(text({}))
        run(self.repo, "add", ".")
        run(self.repo, "commit", "-qm", "Start")
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", self.server], check=True)
        run(self.repo, "remote", "add", "origin", str(self.server))
        run(self.repo, "push", "-q", "-u", "origin", "main")
        subprocess.run(["git", "clone", "-q", self.server, self.mate], check=True)
        self._configure(self.mate, folder)

    @staticmethod
    def _configure(path, folder):
        hooks = folder / "no-hooks"
        hooks.mkdir(exist_ok=True)
        for key, value in (
            ("user.name", "Someone"),
            ("user.email", "someone@example.invalid"),
            ("core.hooksPath", str(hooks)),
            ("core.autocrlf", "false"),
        ):
            run(path, "config", key, value)

    def patch(self, changes, file="main.txt", base=None) -> bytes:
        target = self.repo / file
        before = target.read_text()
        if base is not None:
            target.write_text(base)
            run(self.repo, "add", file)
        target.write_text(text(changes))
        data = run(self.repo, "diff", "--binary", "--full-index")
        run(self.repo, "reset", "-q")
        target.write_text(before)
        return data

    def team_pushes(self, changes=None, file="other.txt", message="Teamwork"):
        run(self.mate, "pull", "-q", "--ff-only")
        (self.mate / file).write_text(text(changes or {30: f"by the team {time.time_ns()}"}))
        run(self.mate, "add", ".")
        run(self.mate, "commit", "-qm", message)
        run(self.mate, "push", "-q")

    def user_commits(self):
        (self.repo / "own.txt").write_text("own")
        run(self.repo, "add", "own.txt")
        run(self.repo, "commit", "-qm", "Own")

    def goes_offline(self, away=True):
        old, new = self.server, self.server.with_name(self.server.name + "-away")
        (old if away else new).rename(new if away else old)

    def subjects(self, repo=None):
        return run(repo or self.repo, "log", "--format=%s").decode().split("\n")[:-1]

    def on_server(self):
        return self.subjects(self.server)

    def changed(self):
        return bool(run(self.repo, "status", "--porcelain", "--untracked-files=no").strip())


@pytest.fixture
def team(tmp_path):
    return Team(tmp_path)


@pytest.fixture
def opened(qtbot, tmp_path):
    """Opens patches in a window whose update questions are answered from a list."""
    windows = []

    def open_patches(patches, repos, options=(), answers=(), messages=True, off=(), wait=True):
        store = Store(tmp_path / f"settings-{len(windows)}")
        for team in repos:
            store.remember(team.repo)
        for key in options:
            store.set(key, True)
        store.set("skip_update_check", [str(t.repo) for t in off])
        paths = []
        for name, data in patches:
            paths.append(tmp_path / f"{len(windows)}-{name}.patch")
            paths[-1].write_bytes(data)
        window = MainWindow(store, [str(p) for p in paths])
        qtbot.addWidget(window)
        window.questions = []
        replies = list(answers)

        def ask(kind, items):
            window.questions.append((kind, items))
            assert replies, f"unexpected question: {kind} {[i[0].status for i in items]}"
            answer = replies.pop(0)
            if callable(answer):
                answer = answer()
            return answer if isinstance(answer, tuple) else (answer, False)

        window.ask_update = ask
        window.show()
        qtbot.waitUntil(
            lambda: (
                window.tab_count() == len(paths)
                and (
                    window.idle()
                    if wait
                    else window.engine is not None and not any(t.busy() for t in window.tabs())
                )
            ),
            timeout=20000,
        )
        for (name, _), tab in zip(patches, window.tabs(), strict=True):
            if messages:
                tab.commit_panel.editor.setPlainText(f"Apply {name}")
        windows.append(window)
        return window

    return open_patches


def settle(qtbot, window):
    qtbot.waitUntil(lambda: window.idle() and not window.asking, timeout=20000)


def go(qtbot, window, tab=None):
    tab = tab or window.current_tab()
    window.select_tab(tab)
    if tab.review and not tab._applied and not tab.ack.isChecked():
        tab.ack.setChecked(True)
    window.primary()
    settle(qtbot, window)
    return tab


# every state of a repository with every set of switches


def current(team):
    pass


def ahead(team):
    team.user_commits()


def elsewhere_changed(team):
    team.team_pushes()


def same_file_changed(team):
    team.team_pushes({50: "team"}, "main.txt")


def same_line_changed(team):
    team.team_pushes({5: "team"}, "main.txt")


def already_there(team):
    team.team_pushes({5: "patched"}, "main.txt")


def diverged(team):
    team.user_commits()
    team.team_pushes()


def offline(team):
    team.goes_offline()


def no_upstream(team):
    run(team.repo, "branch", "--unset-upstream")


def detached(team):
    run(team.repo, "checkout", "-q", "--detach")


SWITCHES = [(), CHAIN[:1], CHAIN]


@pytest.mark.parametrize("options", SWITCHES)
@pytest.mark.parametrize("prepare", [current, ahead, no_upstream])
def test_no_question_when_nothing_is_missing(qtbot, team, opened, prepare, options):
    prepare(team)
    patch = team.patch({5: "patched"})
    window = opened([("p", patch)], [team], options)
    tab = go(qtbot, window)
    assert window.questions == []
    expected = ["applied", "committed", "pushed"][len(options)]
    if prepare is no_upstream and expected == "pushed":
        expected = "committed"
    assert tab.stage == expected
    assert "patched" in (team.repo / "main.txt").read_text()


def test_a_detached_head_is_applied_without_a_question(qtbot, team, opened):
    detached(team)
    window = opened([("p", team.patch({5: "patched"}))], [team])
    tab = go(qtbot, window)
    assert window.questions == []
    assert tab.stage == "applied"


@pytest.mark.parametrize("options", SWITCHES)
def test_update_first_then_everything_else(qtbot, team, opened, options):
    patch = team.patch({5: "patched"})
    elsewhere_changed(team)
    window = opened([("p", patch)], [team], options, ["update"])
    tab = go(qtbot, window)
    ((kind, ((state, _, shared),)),) = window.questions
    assert (kind, state.status, state.behind, shared) == ("apply", "behind", 1, [])
    assert tab.stage == ["applied", "committed", "pushed"][len(options)]
    subjects = ["Teamwork", "Start"]
    assert team.subjects() == (["Apply p"] if options else []) + subjects
    assert team.on_server() == (["Apply p"] if options == CHAIN else []) + subjects
    assert "by the team" in (team.repo / "other.txt").read_text()
    assert "patched" in (team.repo / "main.txt").read_text()


@pytest.mark.parametrize("options", SWITCHES)
@pytest.mark.parametrize(
    "prepare", [elsewhere_changed, same_file_changed, same_line_changed, already_there, diverged]
)
def test_apply_only_leaves_the_branch_alone(qtbot, team, opened, prepare, options):
    patch = team.patch({5: "patched"})
    prepare(team)
    before, server = team.subjects(), team.on_server()
    window = opened([("p", patch)], [team], options, ["skip"])
    tab = go(qtbot, window)
    assert len(window.questions) == 1
    assert tab.stage == "applied"
    assert team.subjects() == before
    assert team.on_server() == server
    assert "patched" in (team.repo / "main.txt").read_text()
    message = tab.status_label.text()
    assert ("not committed (1 commit behind origin/main)" in message) == bool(options)


@pytest.mark.parametrize("prepare", [elsewhere_changed, same_file_changed, diverged, offline])
def test_cancel_changes_nothing_and_can_be_repeated(qtbot, team, opened, prepare):
    patch = team.patch({5: "patched"})
    prepare(team)
    before = team.subjects()
    window = opened([("p", patch)], [team], CHAIN, ["cancel", "skip"])
    tab = go(qtbot, window)
    assert tab.stage == "review"
    assert tab.status_label.text() == "Apply cancelled"
    assert tab.ack.isChecked()
    assert tab.apply_button.isEnabled()
    assert team.subjects() == before
    assert not team.changed()
    window.primary()
    settle(qtbot, window)
    assert len(window.questions) == 2
    assert tab.stage != "review"


def test_update_that_changes_the_same_file_needs_a_new_review(qtbot, team, opened):
    patch = team.patch({5: "patched"})
    same_file_changed(team)
    window = opened([("p", patch)], [team], CHAIN, ["update"])
    tab = go(qtbot, window)
    assert window.questions[0][1][0][1:] == ("ready", ["main.txt"])
    assert tab.stage == "review"
    assert "review reset" in tab.status_label.text()
    assert not tab.ack.isChecked()
    assert not team.changed()
    assert "team" in tab.review.before[0].content.decode()
    go(qtbot, window)
    assert len(window.questions) == 1
    assert tab.stage == "pushed"
    assert team.on_server() == ["Apply p", "Teamwork", "Start"]
    assert (team.repo / "main.txt").read_text() == text({5: "patched", 50: "team"})


def test_update_that_changes_the_same_line_explains_the_conflict(qtbot, team, opened):
    patch = team.patch({5: "patched"})
    same_line_changed(team)
    window = opened([("p", patch)], [team], CHAIN, ["update"])
    tab = go(qtbot, window)
    assert window.questions[0][1][0][1] == "conflict"
    assert "No longer matches: main.txt was changed" in tab.status_label.text()
    assert (team.repo / "main.txt").read_text() == text({5: "team"})
    assert not tab.apply_button.isEnabled()


def test_update_that_contains_the_patch_ends_there(qtbot, team, opened):
    patch = team.patch({5: "patched"})
    already_there(team)
    window = opened([("p", patch)], [team], CHAIN, ["update"])
    tab = go(qtbot, window)
    assert window.questions[0][1][0][1] == "applied"
    assert "Already applied and pushed" in tab.status_label.text()
    assert not tab.update_button.isVisibleTo(tab)
    assert not team.changed()


@pytest.mark.parametrize("options", SWITCHES[:2])
def test_offline_can_be_ignored(qtbot, team, opened, options):
    patch = team.patch({5: "patched"})
    offline(team)
    window = opened([("p", patch)], [team], options, ["skip"])
    assert window.questions == []
    assert window.current_tab().update_button.text().strip() == "Not checked"
    tab = go(qtbot, window)
    assert window.questions[0][1][0][0].status == "failed"
    assert tab.stage == ["applied", "committed"][len(options)]


def test_offline_can_be_tried_again(qtbot, team, opened):
    patch = team.patch({5: "patched"})
    offline(team)

    def back_online():
        team.goes_offline(False)
        team.team_pushes()
        return "retry"

    window = opened([("p", patch)], [team], CHAIN, [back_online, "update"])
    tab = go(qtbot, window)
    assert [q[1][0][0].status for q in window.questions] == ["failed", "behind"]
    assert tab.stage == "pushed"
    assert team.on_server() == ["Apply p", "Teamwork", "Start"]


def test_checks_can_be_switched_off_for_one_repository(qtbot, tmp_path, team, opened, monkeypatch):
    asked = []
    real = MainWindow.look_for_updates.__globals__["check_updates"]

    def spy(engine, root, prompts=False):
        asked.append(root.name)
        return real(engine, root, prompts)

    monkeypatch.setattr("patch2repo.window.check_updates", spy)
    monkeypatch.setattr("patch2repo.review.check_updates", spy)
    other = Team(tmp_path, "tool")
    patches = [("a", team.patch({5: "patched"})), ("b", other.patch({7: "tool"}, "other.txt"))]
    run(other.repo, "mv", "main.txt", "renamed.txt")
    run(other.repo, "commit", "-qm", "Rename")
    run(other.repo, "push", "-q")
    team.team_pushes()
    window = opened(patches[:1], [team], (), off=[team])
    tab = window.current_tab()
    assert not tab.update_button.isVisibleTo(tab)
    go(qtbot, window)
    assert (asked, window.questions, tab.stage) == ([], [], "applied")


def test_the_question_can_switch_the_check_off(qtbot, team, opened):
    patch = team.patch({5: "patched"})
    team.team_pushes()
    window = opened([("p", patch)], [team], (), [("skip", True)])
    tab = go(qtbot, window)
    assert tab.stage == "applied"
    assert not window.checks_updates(team.repo)
    assert window.store.get("skip_update_check") == [str(team.repo)]
    assert not tab.update_button.isVisibleTo(tab)


def test_update_and_switch_off_still_updates(qtbot, team, opened):
    patch = team.patch({5: "patched"})
    team.team_pushes()
    window = opened([("p", patch)], [team], CHAIN, [("update", True)])
    tab = go(qtbot, window)
    assert tab.stage == "pushed"
    assert not window.checks_updates(team.repo)


def test_the_menu_switches_the_check(qtbot, team, opened):
    patch = team.patch({5: "patched"})
    team.team_pushes()
    window = opened([("p", patch)], [team])
    tab = window.current_tab()
    window._update_repo_actions()
    assert window._updates_action.isChecked()
    assert "app" in window._updates_action.text()
    window._updates_action.trigger()
    assert not window.checks_updates(team.repo)
    assert not tab.update_button.isVisibleTo(tab)
    window._updates_action.trigger()
    settle(qtbot, window)
    assert tab.update_button.isVisibleTo(tab)
    assert tab.update_button.text().split() == ["Update", "1"]


def test_only_applied_repositories_are_checked_too(qtbot, team, opened):
    patch = team.patch({5: "patched"})
    team.team_pushes()
    window = opened([("p", patch)], [team], CHAIN, ["update"])
    window.set_commits_elsewhere(team.repo, True)
    tab = go(qtbot, window)
    assert tab.stage == "applied"
    assert team.subjects() == ["Teamwork", "Start"]
    run(team.repo, "commit", "-qam", "In Visual Studio")
    run(team.repo, "push", "-q")
    qtbot.waitUntil(lambda: tab.stage == "pushed", timeout=10000)


# the button


def test_the_button_updates_and_keeps_the_review(qtbot, team, opened):
    patch = team.patch({5: "patched"})
    team.team_pushes()
    window = opened([("p", patch)], [team])
    tab = window.current_tab()
    assert "1 commit behind origin/main" in tab.status_label.text()
    assert "Teamwork" in tab.update_button.toolTip()
    tab.ack.setChecked(True)
    qtbot.mouseClick(tab.update_button, Qt.MouseButton.LeftButton)
    settle(qtbot, window)
    assert team.subjects() == ["Teamwork", "Start"]
    assert "Still matches after the update" in tab.status_label.text()
    assert tab.ack.isChecked()
    assert tab.update_button.text().strip() == "Up to date"
    go(qtbot, window)
    assert (window.questions, tab.stage) == ([], "applied")


def test_a_patch_for_the_newer_version_fits_after_the_update(qtbot, team, opened):
    newer = text({5: "team"})
    patch = team.patch({5: "patched on top"}, base=newer)
    team.team_pushes({5: "team"}, "main.txt")
    window = opened([("p", patch)], [team], CHAIN)
    tab = window.current_tab()
    assert tab.review is None
    assert "Does not match app, 1 commit behind" in tab.status_label.text()
    qtbot.mouseClick(tab.update_button, Qt.MouseButton.LeftButton)
    settle(qtbot, window)
    assert tab.review is not None
    go(qtbot, window)
    assert (window.questions, tab.stage) == ([], "pushed")


def test_the_button_never_replaces_local_work(qtbot, team, opened):
    patch = team.patch({5: "patched"})
    team.team_pushes()
    (team.repo / "other.txt").write_text("my edit")
    window = opened([("p", patch)], [team], (), ["update", "skip"])
    tab = window.current_tab()
    qtbot.mouseClick(tab.update_button, Qt.MouseButton.LeftButton)
    settle(qtbot, window)
    assert "other.txt" in tab.status_label.text()
    assert "Update blocked by local changes" in tab.status_label.text()
    go(qtbot, window)
    assert tab.stage == "review"
    assert (team.repo / "other.txt").read_text() == "my edit"
    go(qtbot, window)
    assert tab.stage == "applied"
    assert (team.repo / "other.txt").read_text() == "my edit"


def test_the_button_explains_a_branch_that_moved_apart(qtbot, team, opened, monkeypatch):
    diverged(team)
    window = opened([("p", team.patch({5: "patched"}))], [team])
    shown = []
    monkeypatch.setattr(window, "explain_update", shown.append)
    tab = window.current_tab()
    assert tab.update_button.text().strip() == "Not in sync"
    qtbot.mouseClick(tab.update_button, Qt.MouseButton.LeftButton)
    assert shown[0].status == "diverged"


def test_an_update_waits_until_an_edit_is_finished(qtbot, team, opened):
    patch = team.patch({5: "patched"})
    window = opened([("p", patch)], [team])
    tab = window.current_tab()
    tab.edit_result()
    assert tab._editing is not None
    team.team_pushes()
    window.look_for_updates(team.repo, force=True)
    settle(qtbot, window)
    assert not tab.update_button.isEnabled()
    tab.revalidate()
    assert tab._editing is not None
    tab.cancel_edit(ask=False)
    settle(qtbot, window)
    assert tab.review is not None
    assert tab.update_button.isEnabled()


# several patches


def test_series_for_one_repository_asks_once(qtbot, team, opened):
    patches = [(f"{i}", team.patch({5 + 20 * i: f"part {i}"})) for i in range(3)]
    team.team_pushes()
    window = opened(patches, [team], CHAIN, ["update"])
    for tab in window.tabs():
        tab.ack.setChecked(True)
    for tab in window.tabs():
        window.select_tab(tab)
        window.primary()
    settle(qtbot, window)
    assert len(window.questions) == 1
    assert team.on_server() == ["Apply 2", "Apply 1", "Apply 0", "Teamwork", "Start"]
    assert (team.repo / "main.txt").read_text() == text({5: "part 0", 25: "part 1", 45: "part 2"})


def test_apply_only_is_remembered_until_the_server_moves(qtbot, team, opened):
    patches = [(f"{i}", team.patch({5 + 20 * i: f"part {i}"})) for i in range(3)]
    team.team_pushes()
    window = opened(patches, [team], CHAIN, ["skip", "skip"])
    first, second, third = window.tabs()
    go(qtbot, window, first)
    go(qtbot, window, second)
    assert len(window.questions) == 1
    team.team_pushes()
    go(qtbot, window, third)
    assert len(window.questions) == 2
    assert [t.stage for t in window.tabs()] == ["applied"] * 3


def test_apply_all_asks_one_question_for_all_repositories(qtbot, tmp_path, opened):
    names = ("behind", "current", "offline", "apart")
    teams = [Team(tmp_path, name) for name in names]
    patches = []
    for i, (name, team) in enumerate(zip(names, teams, strict=True)):
        unique = f"{name}.txt"
        for place in (team.repo, team.mate):
            (place / unique).write_text(text({}))
        run(team.repo, "add", ".")
        run(team.repo, "commit", "-qm", "Unique")
        run(team.repo, "push", "-q")
        (team.mate / unique).unlink()
        patches.append((name, team.patch({5 + i: name}, unique)))
    behind, now, away, apart = teams
    behind.team_pushes()
    diverged(apart)
    away.goes_offline()
    window = opened(patches, teams, CHAIN, ["update"])
    for tab in window.tabs():
        assert tab.review, tab.status_label.text()
        tab.ack.setChecked(True)
    window.apply_all()
    settle(qtbot, window)
    ((kind, items),) = window.questions
    assert kind == "apply"
    assert sorted((s.name, s.status) for s, _, _ in items) == [
        ("apart", "diverged"),
        ("behind", "behind"),
        ("offline", "failed"),
    ]
    stages = {
        tab.target().rsplit("/", 1)[-1].rsplit("\\", 1)[-1]: tab.stage for tab in window.tabs()
    }
    assert stages["behind"] == "pushed"
    assert stages["current"] == "pushed"
    assert stages["offline"] == "committed"
    assert behind.on_server()[:2] == ["Apply behind", "Teamwork"]


@pytest.mark.parametrize("answer", ["cancel", "skip"])
def test_apply_all_can_be_cancelled_or_go_on_without(qtbot, team, opened, answer):
    patches = [(f"{i}", team.patch({5 + 20 * i: f"part {i}"})) for i in range(2)]
    team.team_pushes()
    window = opened(patches, [team], CHAIN, [answer])
    for tab in window.tabs():
        tab.ack.setChecked(True)
    window.apply_all()
    settle(qtbot, window)
    assert len(window.questions) == 1
    assert team.subjects() == ["Start"]
    expected = "review" if answer == "cancel" else "applied"
    assert [tab.stage for tab in window.tabs()] == [expected] * 2
    assert all(not tab.status.working for tab in window.tabs())


def test_apply_all_skips_patches_that_need_a_new_review(qtbot, tmp_path, opened):
    one, two = Team(tmp_path, "one"), Team(tmp_path, "two")
    for team in (one, two):
        run(team.repo, "mv", "main.txt", f"{team.repo.name}.txt")
        run(team.repo, "commit", "-qm", "Rename")
        run(team.repo, "push", "-q")
    patches = [
        ("one", one.patch({5: "patched"}, "one.txt")),
        ("two", two.patch({5: "patched"}, "two.txt")),
    ]
    one.team_pushes({50: "team"}, "one.txt")
    window = opened(patches, [one, two], CHAIN, ["update"])
    first, second = window.tabs()
    for tab in (first, second):
        tab.ack.setChecked(True)
    window.apply_all()
    settle(qtbot, window)
    assert (first.stage, second.stage) == ("review", "pushed")
    assert "skipped: 0-one.patch" in window.current_tab().status_label.text()
    go(qtbot, window, first)
    assert first.stage == "pushed"
    assert len(window.questions) == 1


# committing later


def test_commit_asks_when_someone_pushed_meanwhile(qtbot, team, opened):
    window = opened([("p", team.patch({5: "patched"}))], [team], (), ["update"])
    tab = go(qtbot, window)
    assert (tab.stage, window.questions) == ("applied", [])
    team.team_pushes()
    window._update_states.clear()
    go(qtbot, window)
    assert window.questions[0][0] == "commit"
    assert tab.stage == "committed"
    assert team.subjects() == ["Apply p", "Teamwork", "Start"]
    go(qtbot, window)
    assert tab.stage == "pushed"


def test_commit_without_the_update_holds_back_the_push(qtbot, team, opened):
    window = opened([("p", team.patch({5: "patched"}))], [team], (), ["skip"])
    tab = go(qtbot, window)
    team.team_pushes()
    window._update_states.clear()
    for key in CHAIN:
        window.set_option(key, True)
    go(qtbot, window)
    assert tab.stage == "committed"
    assert "not pushed (1 commit behind" in tab.status_label.text()
    assert team.on_server() == ["Teamwork", "Start"]


def test_commit_all_asks_once(qtbot, team, opened):
    (team.repo / "second.txt").write_text(text({}))
    run(team.repo, "add", ".")
    run(team.repo, "commit", "-qm", "Second")
    run(team.repo, "push", "-q")
    patches = [
        ("a", team.patch({5: "patched"})),
        ("b", team.patch({45: "patched"}, "second.txt")),
    ]
    window = opened(patches, [team], (), ["update"])
    for tab in window.tabs():
        go(qtbot, window, tab)
    team.team_pushes()
    window._update_states.clear()
    window.commit_all()
    settle(qtbot, window)
    assert [q[0] for q in window.questions] == ["commit"]
    assert team.subjects() == ["Apply b", "Apply a", "Teamwork", "Second", "Start"]
    assert window.push_all_button.isVisible()


def test_offline_commits_are_not_interrupted(qtbot, team, opened):
    window = opened([("p", team.patch({5: "patched"}))], [team])
    tab = go(qtbot, window)
    offline(team)
    window._update_states.clear()
    go(qtbot, window)
    assert (tab.stage, window.questions) == ("committed", [])


def test_a_push_that_loses_the_race_is_explained(qtbot, team, opened, monkeypatch):
    window = opened([("p", team.patch({5: "patched"}))], [team], CHAIN)
    commit = window.engine.commit

    def slow_commit(*args):
        result = commit(*args)
        team.team_pushes()
        return result

    monkeypatch.setattr(window.engine, "commit", slow_commit)
    tab = go(qtbot, window)
    assert tab.stage == "committed"
    assert "Push refused, the server has newer commits" in tab.status_label.text()
    assert "Click Push to try again" not in tab.status_label.text()


# time and other programs


def test_a_recent_result_is_used_only_while_nothing_happened(qtbot, team, opened):
    window = opened([("p", team.patch({5: "patched"}))], [team])
    assert window.recent_update_state(team.repo).status == "current"
    run(team.repo, "commit", "-q", "--allow-empty", "-m", "Elsewhere")
    assert window.recent_update_state(team.repo) is None


def test_a_pull_in_another_program_is_noticed(qtbot, team, opened):
    newer = text({5: "team"})
    patch = team.patch({5: "patched on top"}, base=newer)
    team.team_pushes({5: "team"}, "main.txt")
    window = opened([("p", patch)], [team])
    tab = window.current_tab()
    assert tab.review is None
    run(team.repo, "pull", "-q", "--ff-only")
    window._recheck_updates()
    settle(qtbot, window)
    assert tab.review is not None
    assert tab.update_button.text().strip() == "Up to date"


def endless(engine, root, prompts=False):
    while True:
        cancel.check()
        time.sleep(0.01)


def test_closing_during_a_check(qtbot, team, opened, monkeypatch):
    window = opened([("p", team.patch({5: "patched"}))], [team])
    tab = window.current_tab()
    window._update_states.clear()
    monkeypatch.setattr("patch2repo.window.check_updates", endless)
    monkeypatch.setattr("patch2repo.review.check_updates", endless)
    window.look_for_updates(team.repo, force=True)
    qtbot.wait(30)
    tab.ack.setChecked(True)
    tab.apply()
    qtbot.waitUntil(lambda: tab._job is not None)
    assert not window.close()
    assert "Update check running" in tab.status_label.text()
    started = time.monotonic()
    assert window.close()
    assert time.monotonic() - started < 2
    assert not team.changed()


def test_a_background_check_never_keeps_the_window_open(qtbot, team, opened, monkeypatch):
    window = opened([("p", team.patch({5: "patched"}))], [team])
    monkeypatch.setattr("patch2repo.window.check_updates", endless)
    window.look_for_updates(team.repo, force=True)
    qtbot.wait(30)
    assert window.close()


def test_closing_a_tab_during_its_check(qtbot, team, opened, monkeypatch):
    patches = [("a", team.patch({5: "patched"})), ("b", team.patch({45: "patched"}))]
    window = opened(patches, [team])
    first, second = window.tabs()
    window._update_states.clear()
    monkeypatch.setattr("patch2repo.review.check_updates", endless)
    for tab in (first, second):
        tab.ack.setChecked(True)
        tab.apply()
    monkeypatch.undo()
    assert second._pending is not None
    assert window.close_tab(first)
    settle(qtbot, window)
    assert second.stage == "applied"


def test_two_questions_are_asked_one_after_the_other(qtbot, tmp_path, opened):
    teams = [Team(tmp_path, "one"), Team(tmp_path, "two")]
    for team in teams:
        run(team.repo, "mv", "main.txt", f"{team.repo.name}.txt")
        run(team.repo, "commit", "-qm", "Rename")
        run(team.repo, "push", "-q")
    patches = [(t.repo.name, t.patch({5: "patched"}, f"{t.repo.name}.txt")) for t in teams]
    for team in teams:
        team.team_pushes()
    window = opened(patches, teams)
    open_now, most = [], []

    def ask(kind, items):
        open_now.append(items[0][0].name)
        most.append(len(open_now))
        window.asking = True
        qtbot.wait(300)
        window.asking = False
        open_now.pop()
        return "skip", False

    window.ask_update = ask
    for tab in window.tabs():
        tab.ack.setChecked(True)
        tab.apply()
    settle(qtbot, window)
    assert most == [1, 1]
    assert [tab.stage for tab in window.tabs()] == ["applied"] * 2


# the dialog itself


def state(status, tmp_path, **values):
    base = {"branch": "main", "upstream": "origin/main", "behind": 3}
    if status == "diverged":
        base["ahead"] = 1
    if status == "failed":
        base = {"problem": "The server did not answer in time."}
    commits = tuple(Incoming(f"abc{i}", "Ada", f"Subject {i}") for i in range(3))
    if status == "behind":
        base["commits"] = commits
    return UpdateState(tmp_path / "shop", status, **{**base, **values})


@pytest.mark.parametrize(
    "kind,status,outlook,shared,choices,default,words",
    [
        ("apply", "behind", "", [], ["skip", "update"], "update", "does not touch the files"),
        ("apply", "behind", "ready", ["a"], ["skip", "update"], "update", "review the patch once"),
        ("apply", "behind", "conflict", ["a"], ["skip", "update"], "update", "need a new patch"),
        ("apply", "behind", "applied", ["a"], ["skip", "update"], "update", "already contains"),
        ("apply", "diverged", "", [], ["skip"], "", "does not merge them"),
        ("apply", "failed", "", [], ["retry", "skip"], "retry", "did not answer in time"),
        ("commit", "behind", "", [], ["skip", "update"], "update", "does not touch the files"),
        ("commit", "behind", "", ["a"], ["skip"], "", "cannot be installed before this commit"),
    ],
)
def test_dialog_offers_only_what_is_possible(
    qtbot, tmp_path, kind, status, outlook, shared, choices, default, words
):
    dialog = UpdateDialog(None, kind, [(state(status, tmp_path), outlook, shared)])
    qtbot.addWidget(dialog)
    assert [b.property("choice") for b in dialog.buttons()] == choices
    labels = " ".join(label.text() for label in dialog.findChildren(QLabel))
    assert words in labels
    chosen = [b for b in dialog.findChildren(QPushButton) if b.isDefault()]
    assert (chosen[0].property("choice") or "") == default
    assert dialog.stop.text() == "Don't check shop for updates again"
    dialog.stop.setChecked(True)
    dialog.show()
    for button in dialog.buttons():
        button.click()
        assert dialog.choice == button.property("choice")
    assert dialog.stops_checking()


def test_dialog_for_several_repositories(qtbot, tmp_path):
    items = [(state(s, tmp_path), "", []) for s in ("behind", "diverged", "failed")]
    dialog = UpdateDialog(None, "apply", items)
    qtbot.addWidget(dialog)
    assert [b.property("choice") for b in dialog.buttons()] == ["skip", "update"]
    assert not dialog.stops_checking()
    dialog.reject()
    assert dialog.choice == "cancel"


def test_names_from_the_server_are_shown_as_plain_text(qtbot, tmp_path):
    nasty = Incoming("abc", "<b>Ada</b>", "<img src=x> &amp; subject")
    dialog = UpdateDialog(None, "apply", [(state("behind", tmp_path, commits=(nasty,)), "", [])])
    qtbot.addWidget(dialog)
    label = next(x for x in dialog.findChildren(QLabel) if x.objectName() == "commitText")
    assert label.textFormat() == Qt.TextFormat.PlainText


@pytest.fixture
def slow_server(monkeypatch):
    """The server answers once the event is set."""
    answer = threading.Event()

    def slow(*args, **kwargs):
        assert answer.wait(20)
        return check(*args, **kwargs)

    monkeypatch.setattr("patch2repo.window.check_updates", slow)
    yield answer
    answer.set()


def for_newer(team):
    """A patch that only fits after the teammate's commit."""
    patch = team.patch({5: "patched on top"}, base=text({5: "team"}))
    team.team_pushes({5: "team"}, "main.txt")
    return patch


# a patch that does not fit while the server is still being asked


def test_a_mismatch_waits_for_the_server(qtbot, team, opened, slow_server):
    window = opened([("p", for_newer(team))], [team], wait=False)
    tab = window.current_tab()
    assert tab.review is None
    assert tab.status_label.text() == "Checking app for updates…"
    assert tab.status.working
    assert tab.status.spinner.frame >= 0
    assert tab.state()[2] == "working"
    frame = tab.status.spinner.frame
    qtbot.waitUntil(lambda: tab.status.spinner.frame > frame + 3, timeout=3000)
    assert "match" not in tab.status_label.text()
    slow_server.set()
    qtbot.waitUntil(lambda: not tab.status.active, timeout=10000)
    assert tab.status_label.text() == "Does not match app, 1 commit behind origin/main"
    assert tab.status.tone == "warn"
    assert tab.status.spinner.frame == -1
    assert tab.update_button.isEnabled()
    qtbot.mouseClick(tab.update_button, Qt.MouseButton.LeftButton)
    settle(qtbot, window)
    assert tab.review is not None


@pytest.mark.parametrize("away", [False, True])
def test_the_mismatch_is_shown_when_the_server_has_no_answer(
    qtbot, team, opened, slow_server, away
):
    patch = team.patch({5: "patched on top"}, base=text({5: "other"}))
    if away:
        team.goes_offline()
    window = opened([("p", patch)], [team], wait=False)
    tab = window.current_tab()
    assert tab.status.working
    slow_server.set()
    qtbot.waitUntil(lambda: not tab.status.active, timeout=10000)
    assert tab.status.tone == "warn"
    assert "match" in tab.status_label.text()
    assert "behind" not in tab.status_label.text()
    assert tab.state()[2] != "working"
    assert tab.tabs.currentIndex() == TAB_LOG


def test_switching_the_check_off_shows_the_mismatch(qtbot, team, opened, slow_server):
    window = opened([("p", for_newer(team))], [team], wait=False)
    tab = window.current_tab()
    assert tab.status.working
    window.set_checks_updates(tab.target(), False)
    assert tab.status.tone == "warn"
    assert not tab.status.active


def test_checking_again_while_the_server_is_asked(qtbot, team, opened, slow_server):
    window = opened([("p", for_newer(team))], [team], wait=False)
    tab = window.current_tab()
    qtbot.mouseClick(tab.check_button, Qt.MouseButton.LeftButton)
    assert tab.busy()
    qtbot.waitUntil(lambda: not tab.busy(), timeout=10000)
    assert tab.status_label.text() == "Checking app for updates…"
    slow_server.set()
    qtbot.waitUntil(lambda: not tab.status.active, timeout=10000)
    assert "1 commit behind" in tab.status_label.text()


def test_a_fitting_patch_can_be_reviewed_while_the_server_is_asked(
    qtbot, team, opened, slow_server
):
    patch = team.patch({5: "patched"})
    team.team_pushes()
    window = opened([("p", patch)], [team], wait=False)
    tab = window.current_tab()
    assert tab.review is not None
    assert not tab.status.working
    assert tab.status.active
    assert tab.status.activity.text() == "Checking for updates…"
    assert tab.status.spinner.frame >= 0
    slow_server.set()
    qtbot.waitUntil(lambda: not tab.status.active, timeout=10000)
    assert tab.status.activity.text() == ""
    assert tab.status_label.text() == "Matches app, 1 commit behind origin/main"
