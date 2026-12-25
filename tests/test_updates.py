"""Update checks and fast-forwards against real repositories with a teammate."""

import os
import subprocess
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import run

from patch2repo import cancel
from patch2repo.engine import PatchError
from patch2repo.patch import Patch
from patch2repo.updates import (
    UpdateError,
    UpdateState,
    check,
    clean_detail,
    forecast,
    reason,
    update,
)


def push(repo, *args):
    run(repo, "push", "-q", *args)


@pytest.fixture
def team(tmp_path, repo):
    """The user's repository, its server and a teammate's clone."""
    server = tmp_path / "server.git"
    subprocess.run(["git", "init", "-q", "--bare", str(server)], check=True)
    run(repo, "remote", "add", "origin", str(server))
    branch = run(repo, "symbolic-ref", "--short", "HEAD").decode().strip()
    push(repo, "-u", "origin", branch)
    run(server, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
    mate = tmp_path / "mate"
    subprocess.run(["git", "clone", "-q", str(server), str(mate)], check=True)
    run(mate, "config", "user.name", "Mate")
    run(mate, "config", "user.email", "mate@example.invalid")

    def work(message="Teamwork", files=None, delete=(), force=()):
        for name, text in (files if files is not None else {"team.txt": message}).items():
            target = mate / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(text if isinstance(text, bytes) else text.encode())
        for name in delete:
            (mate / name).unlink()
        run(mate, "add", "-A", *force)
        run(mate, "commit", "-q", "--allow-empty", "-m", message)
        push(mate)
        return run(mate, "rev-parse", "HEAD").decode().strip()

    return SimpleNamespace(repo=repo, server=server, mate=mate, branch=branch, work=work)


def head(repo) -> str:
    return run(repo, "rev-parse", "HEAD").decode().strip()


def fingerprint(repo) -> dict:
    """Everything an update check must leave alone."""
    git_dir = repo / ".git"
    files = {
        str(p.relative_to(repo)): p.read_bytes()
        for p in repo.rglob("*")
        if p.is_file() and git_dir not in p.parents
    }
    return {
        "files": files,
        "index": (git_dir / "index").read_bytes(),
        "refs": run(repo, "for-each-ref"),
        "head": (git_dir / "HEAD").read_bytes(),
        "config": (git_dir / "config").read_bytes(),
        "stash": run(repo, "stash", "list"),
    }


def test_current_branch_needs_nothing(engine, team):
    state = check(engine, team.repo)
    assert (state.status, state.behind, state.ahead) == ("current", 0, 0)
    (team.repo / "own.txt").write_text("own")
    run(team.repo, "add", "own.txt")
    run(team.repo, "commit", "-qm", "Not pushed")
    state = check(engine, team.repo)
    assert (state.status, state.ahead) == ("current", 1)


def test_check_reports_new_commits_and_changes_nothing(engine, team):
    team.work("First of the team", {"team.txt": "1"})
    tip = team.work("Second of the team", {"deep/er/file.txt": "2"})
    before = fingerprint(team.repo)
    state = check(engine, team.repo)
    assert state.status == "behind"
    assert (state.behind, state.ahead, state.tip) == (2, 0, tip)
    assert [c.subject for c in state.commits] == ["Second of the team", "First of the team"]
    assert state.commits[0].author == "Mate"
    assert state.paths == {"team.txt", "deep/er/file.txt"}
    assert state.upstream == f"origin/{team.branch}"
    assert fingerprint(team.repo) == before


def test_update_moves_forward_and_keeps_unrelated_work(engine, team):
    (team.repo / "staged.txt").write_text("staged")
    run(team.repo, "add", "staged.txt")
    (team.repo / "staged.txt").write_text("staged, then edited")
    (team.repo / "untracked.txt").write_text("untracked")
    tip = team.work("Team", {"team.txt": "new", "deep/er/file.txt": "new"})
    result = update(engine, check(engine, team.repo))
    assert (result.commits, result.files, result.submodules) == (1, 2, ())
    assert head(team.repo) == tip
    assert (team.repo / "team.txt").read_text() == "new"
    assert (team.repo / "staged.txt").read_text() == "staged, then edited"
    assert run(team.repo, "show", ":staged.txt") == b"staged"
    assert (team.repo / "untracked.txt").read_text() == "untracked"
    assert run(team.repo, "rev-parse", "@{u}").decode().strip() == tip
    assert check(engine, team.repo).status == "current"
    assert engine.unpushed(team.repo, team.branch)[1] == 0


def test_update_handles_renames_deletes_and_directories(engine, team):
    team.work("Start", {"old/name.txt": "text", "plain": "file", "gone.txt": "x"})
    update(engine, check(engine, team.repo))
    (team.mate / "new").mkdir()
    (team.mate / "old/name.txt").rename(team.mate / "new/name.txt")
    (team.mate / "plain").unlink()
    team.work("Move", {"plain/inside.txt": "now a folder"}, delete=["gone.txt"])
    update(engine, check(engine, team.repo))
    assert not (team.repo / "old").exists()
    assert not (team.repo / "gone.txt").exists()
    assert (team.repo / "new/name.txt").read_text() == "text"
    assert (team.repo / "plain/inside.txt").read_text() == "now a folder"
    assert not run(team.repo, "status", "--porcelain").strip()


def edited(repo):
    (repo / "hello.cpp").write_text("my edit\n")


def staged(repo):
    (repo / "hello.cpp").write_text("my edit\n")
    run(repo, "add", "hello.cpp")


def staged_and_reverted(repo):
    text = (repo / "hello.cpp").read_text()
    staged(repo)
    (repo / "hello.cpp").write_text(text)


def deleted(repo):
    (repo / "hello.cpp").unlink()


def assumed_unchanged(repo):
    run(repo, "update-index", "--assume-unchanged", "hello.cpp")
    edited(repo)


def skipped(repo):
    run(repo, "update-index", "--skip-worktree", "hello.cpp")
    edited(repo)


@pytest.mark.parametrize(
    "prepare", [edited, staged, staged_and_reverted, deleted, assumed_unchanged, skipped]
)
def test_update_refuses_to_replace_local_work(engine, team, prepare):
    team.work("Team edit", {"hello.cpp": "theirs\n", "aaa.txt": "new"})
    prepare(team.repo)
    old = head(team.repo)
    before = fingerprint(team.repo)
    with pytest.raises(UpdateError, match=r"hello\.cpp.*Nothing was changed"):
        update(engine, check(engine, team.repo))
    assert head(team.repo) == old
    assert fingerprint(team.repo) == before


def untracked(repo):
    (repo / "settings.json").write_text("mine")


def ignored(repo):
    (repo / ".git/info/exclude").write_text("settings.json\n")
    (repo / "settings.json").write_text("mine")


@pytest.mark.parametrize("prepare", [untracked, ignored])
def test_update_never_overwrites_a_file_git_does_not_track(engine, team, prepare):
    team.work("Team adds a file", {"settings.json": "theirs"})
    prepare(team.repo)
    with pytest.raises(UpdateError, match=r"settings\.json"):
        update(engine, check(engine, team.repo))
    assert (team.repo / "settings.json").read_text() == "mine"


def test_update_never_replaces_an_untracked_file_by_a_folder(engine, team):
    team.work("Team adds a folder", {"tools/run.txt": "theirs"})
    (team.repo / ".git/info/exclude").write_text("tools\n")
    (team.repo / "tools").write_text("mine")
    with pytest.raises(UpdateError, match="tools"):
        update(engine, check(engine, team.repo))
    assert (team.repo / "tools").read_text() == "mine"


def test_update_never_replaces_an_ignored_folder_by_a_file(engine, team):
    team.work("Team adds a file", {"cache": "theirs"})
    (team.repo / ".git/info/exclude").write_text("cache\n")
    (team.repo / "cache").mkdir()
    (team.repo / "cache/data.txt").write_text("mine")
    with pytest.raises(UpdateError, match="cache"):
        update(engine, check(engine, team.repo))
    assert (team.repo / "cache/data.txt").read_text() == "mine"


def test_user_settings_cannot_turn_the_update_into_a_merge_or_stash(engine, team):
    for key, value in (("merge.ff", "false"), ("merge.autoStash", "true"), ("pull.rebase", "true")):
        run(team.repo, "config", key, value)
    tip = team.work("Team", {"team.txt": "x"})
    (team.repo / "hello.cpp").write_text("my edit\n")
    update(engine, check(engine, team.repo))
    assert head(team.repo) == tip
    assert (team.repo / "hello.cpp").read_text() == "my edit\n"
    assert not run(team.repo, "stash", "list")


def test_diverged_branch_is_reported_and_never_updated(engine, team):
    (team.repo / "own.txt").write_text("own")
    run(team.repo, "add", "own.txt")
    run(team.repo, "commit", "-qm", "Own")
    team.work("Team")
    state = check(engine, team.repo)
    assert (state.status, state.ahead, state.behind) == ("diverged", 1, 1)
    assert state.paths == {"team.txt"}
    old = head(team.repo)
    with pytest.raises(UpdateError):
        update(engine, state)
    assert head(team.repo) == old


def test_rewritten_server_history_counts_as_diverged(engine, team):
    team.work("Old")
    update(engine, check(engine, team.repo))
    run(team.mate, "commit", "-q", "--amend", "-m", "Rewritten")
    push(team.mate, "--force")
    state = check(engine, team.repo)
    assert (state.status, state.ahead, state.behind) == ("diverged", 1, 1)


def test_nothing_to_compare(engine, team, repo):
    run(repo, "checkout", "-q", "--detach")
    assert check(engine, repo).status == "untracked"
    run(repo, "checkout", "-qb", "local-only")
    assert check(engine, repo).status == "untracked"
    run(repo, "checkout", "-q", "--orphan", "empty")
    assert check(engine, repo).status == "untracked"


def test_local_upstream_needs_no_server(engine, repo):
    base = run(repo, "symbolic-ref", "--short", "HEAD").decode().strip()
    run(repo, "checkout", "-q", "--track", "-b", "topic")
    assert check(engine, repo).status == "current"
    run(repo, "checkout", "-q", base)
    (repo / "x.txt").write_text("x")
    run(repo, "add", "x.txt")
    run(repo, "commit", "-qm", "On the base branch")
    run(repo, "checkout", "-q", "topic")
    state = check(engine, repo)
    assert (state.status, state.behind) == ("behind", 1)
    update(engine, state)
    assert (repo / "x.txt").exists()


def test_problems_are_reported_in_plain_words(engine, team):
    run(team.repo, "remote", "set-url", "origin", str(team.server) + "-moved")
    state = check(engine, team.repo)
    assert state.status == "failed"
    assert state.problem == "The server does not know this repository."
    run(team.repo, "remote", "set-url", "origin", str(team.server))
    run(team.server, "update-ref", "-d", f"refs/heads/{team.branch}")
    state = check(engine, team.repo)
    assert state.status == "failed"
    assert "no longer exists on the server" in state.problem


@pytest.mark.parametrize(
    "detail,words",
    [
        ("fatal: unable to access 'https://x/': Could not resolve host: x", "Are you online"),
        ("ssh: connect to host x port 22: Connection timed out", "Are you online"),
        ("Git timed out after 30 seconds.", "did not answer in time"),
        ("fatal: Authentication failed for 'https://x/'", "could not sign in"),
        ("fatal: could not read Username for 'https://x': terminal prompts disabled", "sign in"),
        ("git@x: Permission denied (publickey).", "could not sign in"),
        ("remote: Repository not found.\nfatal: repository 'x' not found", "does not know"),
        ("warning: odd\nfatal: something new", "Something new."),
        ("", "no reason"),
    ],
)
def test_reasons(detail, words):
    assert words in reason(detail)


def test_credentials_never_reach_messages():
    text = "fatal: unable to access 'https://me:secret@host/x.git/': odd"
    assert "secret" not in clean_detail(text)
    assert "secret" not in reason(text)


def test_update_refuses_when_the_repository_moved_on(engine, team):
    team.work("Team")
    state = check(engine, team.repo)
    (team.repo / "own.txt").write_text("own")
    run(team.repo, "add", "own.txt")
    run(team.repo, "commit", "-qm", "Own")
    with pytest.raises(UpdateError, match="changed since the check"):
        update(engine, state)
    run(team.repo, "reset", "-q", "--hard", "HEAD~1")
    run(team.repo, "checkout", "-qb", "other")
    with pytest.raises(UpdateError, match="changed since the check"):
        update(engine, state)


def test_update_uses_exactly_the_checked_commit(engine, team):
    tip = team.work("Shown to the user")
    state = check(engine, team.repo)
    team.work("Later", {"later.txt": "x"})
    update(engine, state)
    assert head(team.repo) == tip
    assert check(engine, team.repo).behind == 1


def test_update_refuses_during_a_merge(engine, team):
    team.work("Team")
    state = check(engine, team.repo)
    (team.repo / ".git/MERGE_HEAD").write_text(head(team.repo) + "\n")
    with pytest.raises(PatchError, match="Finish the active Git operation"):
        update(engine, state)


def test_update_waits_for_a_short_lock(engine, team):
    tip = team.work("Team")
    state = check(engine, team.repo)
    lock = team.repo / ".git/index.lock"
    lock.touch()
    threading.Timer(0.4, lock.unlink).start()
    update(engine, state)
    assert head(team.repo) == tip


@pytest.mark.skipif(os.name == "nt", reason="the failing filter is a POSIX command")
def test_update_that_stops_halfway_is_taken_back(engine, team):
    """A required filter that fails, as Git LFS does when a download breaks."""
    team.work("Start", {"b.txt": "old b", "c.txt": "old c", "folder/keep.txt": "k"})
    update(engine, check(engine, team.repo))
    run(team.repo, "config", "filter.big.smudge", "false")
    run(team.repo, "config", "filter.big.required", "true")
    (team.repo / ".git/info/attributes").write_text("*.bin filter=big\n")
    team.work(
        "Large file",
        {
            "a/new.txt": "new",
            "b.txt": "new b",
            "folder/more.txt": "m",
            "x.bin": "large",
            "z.txt": "z",
        },
        delete=["c.txt"],
    )
    old = head(team.repo)
    before = {k: v for k, v in fingerprint(team.repo).items() if k != "index"}
    with pytest.raises(UpdateError, match="Your files are as before"):
        update(engine, check(engine, team.repo))
    assert head(team.repo) == old
    assert {k: v for k, v in fingerprint(team.repo).items() if k != "index"} == before
    assert not run(team.repo, "status", "--porcelain").strip()
    assert not (team.repo / "a").exists()


@pytest.mark.parametrize("autocrlf", ["true", "false", "input"])
def test_line_ending_settings_do_not_block_an_update(engine, team, autocrlf):
    run(team.repo, "config", "core.autocrlf", autocrlf)
    team.work("Start", {"crlf.txt": b"one\r\ntwo\r\n", "lf.txt": b"one\ntwo\n"})
    update(engine, check(engine, team.repo))
    tip = team.work("Next", {"crlf.txt": b"one\r\n2\r\n", "lf.txt": b"one\n2\n"})
    update(engine, check(engine, team.repo))
    assert head(team.repo) == tip


def test_submodule_pointers_are_reported(engine, team, tmp_path):
    other = tmp_path / "library"
    other.mkdir()
    run(other, "init", "-q")
    run(
        other,
        *("-c", "user.name=a", "-c", "user.email=a@example.invalid"),
        *("commit", "-q", "--allow-empty", "-m", "Library"),
    )
    run(team.mate, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(other), "lib")
    team.work("Add a submodule", {})
    result = update(engine, check(engine, team.repo))
    assert result.submodules == ("lib",)


def test_shallow_clone_can_be_checked_and_updated(engine, team, tmp_path):
    team.work("More history")
    shallow = tmp_path / "shallow"
    subprocess.run(
        ["git", "clone", "-q", "--depth", "1", team.server.as_uri(), str(shallow)], check=True
    )
    assert check(engine, shallow).status == "current"
    tip = team.work("New", {"n.txt": "n"})
    state = check(engine, shallow)
    assert (state.status, state.behind) == ("behind", 1)
    update(engine, state)
    assert head(shallow) == tip


def test_linked_worktree_can_be_checked_and_updated(engine, team, tmp_path):
    run(team.repo, "branch", "side")
    push(team.repo, "-u", "origin", "side")
    tree = tmp_path / "tree"
    run(team.repo, "worktree", "add", "-q", str(tree), "side")
    run(team.mate, "fetch", "-q")
    run(team.mate, "checkout", "-q", "side")
    tip = team.work("On the side", {"side.txt": "s"})
    state = check(engine, tree)
    assert (state.status, state.behind, state.mark != ()) == ("behind", 1, True)
    update(engine, state)
    assert head(tree) == tip


def test_unusual_names_survive(engine, team):
    names = ["ümlaut ä.txt", "with space/#1 [x].txt", "-dash.txt", ":(glob)star.txt"]
    if os.name == "nt":
        names.pop()
    team.work("Names", {name: "x" for name in names})
    state = check(engine, team.repo)
    assert state.paths == set(names)
    (team.repo / "ümlaut ä.txt").write_text("mine")
    with pytest.raises(UpdateError, match="ümlaut"):
        update(engine, state)
    (team.repo / "ümlaut ä.txt").unlink()
    update(engine, state)
    assert all((team.repo / name).exists() for name in names)


def test_forecast_tells_how_the_patch_relates_to_the_update(engine, team, patch):
    team.work("Elsewhere")
    assert forecast(engine, check(engine, team.repo), patch) == "ready"
    text = (team.repo / "hello.cpp").read_text()
    team.work("Same change", {"hello.cpp": text.replace("return 1", "return 2")})
    assert forecast(engine, check(engine, team.repo), patch) == "applied"
    team.work("Other change", {"hello.cpp": text.replace("return 1", "return 9")})
    before = fingerprint(team.repo)
    assert forecast(engine, check(engine, team.repo), patch) == "conflict"
    assert fingerprint(team.repo) == before
    assert isinstance(patch, Patch)


def test_check_can_be_cancelled(engine, team):
    token = cancel.Token()
    token.cancel()
    outcome = []

    def work():
        cancel.current.set(token)
        try:
            check(engine, team.repo)
        except cancel.Cancelled:
            outcome.append("cancelled")

    thread = threading.Thread(target=work)
    thread.start()
    thread.join(5)
    assert outcome == ["cancelled"]


def test_only_a_branch_that_is_behind_can_be_updated(engine, tmp_path):
    for status in ("current", "diverged", "untracked", "failed"):
        with pytest.raises(UpdateError):
            update(engine, UpdateState(Path(tmp_path), status))
