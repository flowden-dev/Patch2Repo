"""Committing and pushing exactly the files of an applied patch."""

import subprocess

import pytest
from conftest import run

from patch2repo.engine import AlreadyApplied, CommitError, commit_message
from patch2repo.patch import Patch


def applied(engine, repo, raw: bytes, name="change.patch"):
    review = engine.review(repo, Patch.parse(raw, name))
    assert engine.apply(review).verified
    return review


def make_patch(repo, change) -> bytes:
    change()
    run(repo, "add", "-N", ".")
    raw = run(repo, "diff", "--binary", "HEAD")
    run(repo, "reset", "-q")
    run(repo, "checkout", "--", ".")
    run(repo, "clean", "-fdxq")
    return raw


def log(repo, *args) -> str:
    return run(repo, "log", "-1", *args).decode()


def test_commit_contains_only_patch_files_and_keeps_other_work(engine, repo):
    (repo / "keep.txt").write_text("base\n")
    (repo / "gone.txt").write_text("old\n")
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "more files")

    def change():
        (repo / "hello.cpp").write_bytes(b"int main() {\n    return 2;\n}\n")
        (repo / "gone.txt").unlink()
        (repo / "new [1].txt").write_text("new\n")

    raw = make_patch(repo, change)
    (repo / "keep.txt").write_text("staged elsewhere\n")
    run(repo, "add", "keep.txt")
    (repo / "scratch.txt").write_text("untracked work\n")
    review = applied(engine, repo, raw)
    plan = engine.commit_plan(review)
    assert set(plan.paths) == {"hello.cpp", "gone.txt", "new [1].txt"}
    assert plan.untracked == ("new [1].txt",)
    assert not plan.warnings and not plan.problem
    message = "Return two\n\n#42 stays in the body\n"
    result = engine.commit(review, message, plan)
    assert result.clean and result.subject == "Return two"
    assert log(repo, "--format=%B").strip() == message.strip()
    committed = run(repo, "show", "--name-status", "--format=", "HEAD").decode().split("\n")
    assert sorted(filter(None, committed)) == ["A\tnew [1].txt", "D\tgone.txt", "M\thello.cpp"]
    status = run(repo, "status", "--porcelain").decode()
    assert "M  keep.txt" in status
    assert "?? scratch.txt" in status


def test_local_edits_and_later_edits_are_reported(engine, repo):
    lines = "".join(f"line {i}\n" for i in range(30))
    (repo / "notes.txt").write_text(lines)
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "notes")
    raw = make_patch(
        repo, lambda: (repo / "notes.txt").write_text(lines.replace("line 2\n", "two\n"))
    )
    (repo / "notes.txt").write_text(lines.replace("line 25\n", "local\n"))
    review = applied(engine, repo, raw)
    assert review.dirty == ("notes.txt",)
    (repo / "hello.cpp").write_text("edited after apply\n")
    plan = engine.commit_plan(review)
    assert plan.dirty == ("notes.txt",)
    assert not plan.edited
    assert "Already changed before the patch" in plan.warnings[0]
    (repo / "notes.txt").write_text("edited after apply\n")
    later = engine.commit_plan(review)
    assert later.edited == ("notes.txt",)
    with pytest.raises(CommitError, match="changed during the commit"):
        engine.commit(review, "Edit notes", plan)
    assert log(repo, "--format=%s") == "notes\n"


def test_ignored_new_file_is_left_out(engine, repo):
    (repo / ".gitignore").write_text("*.log\n")
    run(repo, "add", ".gitignore")
    run(repo, "commit", "-qm", "ignore logs")

    def change():
        (repo / "hello.cpp").write_bytes(b"int main() {\n    return 2;\n}\n")
        (repo / "debug.log").write_text("noise\n")

    raw = make_patch(repo, lambda: (change(), run(repo, "add", "-f", "-N", "debug.log")))
    review = applied(engine, repo, raw)
    plan = engine.commit_plan(review)
    assert plan.ignored == ("debug.log",)
    assert plan.paths == ("hello.cpp",)
    engine.commit(review, "Return two", plan)
    assert "?? debug.log" not in run(repo, "status", "--porcelain").decode()
    assert run(repo, "show", "--name-only", "--format=", "HEAD").decode().split() == ["hello.cpp"]


def test_detached_head_and_missing_identity_block_commit(engine, repo, patch, monkeypatch):
    review = applied(engine, repo, patch.data)
    run(repo, "checkout", "-q", "--detach")
    plan = engine.commit_plan(review)
    assert "detached" in plan.problem
    with pytest.raises(CommitError, match="detached"):
        engine.commit(review, "Return two", plan)
    run(repo, "checkout", "-q", "-")
    run(repo, "config", "--unset", "user.email")
    run(repo, "config", "user.useConfigOnly", "true")
    monkeypatch.setenv("HOME", str(repo.parent / "empty-home"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(repo.parent / "empty-home"))
    monkeypatch.delenv("EMAIL", raising=False)
    assert "name and email" in engine.commit_plan(review).problem


def test_nothing_left_to_commit_after_committing_elsewhere(engine, repo, patch):
    review = applied(engine, repo, patch.data)
    run(repo, "commit", "-qam", "committed in another client")
    plan = engine.commit_plan(review)
    assert plan.empty
    with pytest.raises(CommitError, match="Nothing to commit"):
        engine.commit(review, "Return two", plan)


def test_rejecting_hook_leaves_no_staged_new_files(engine, repo):
    hooks = repo / ".git" / "custom-hooks"
    hooks.mkdir()
    hook = hooks / "pre-commit"
    hook.write_text("#!/bin/sh\necho blocked by hook >&2\nexit 1\n")
    hook.chmod(0o755)
    run(repo, "config", "core.hooksPath", str(hooks))
    raw = make_patch(repo, lambda: (repo / "added.txt").write_text("new\n"))
    review = applied(engine, repo, raw)
    plan = engine.commit_plan(review)
    with pytest.raises(CommitError, match="blocked by hook"):
        engine.commit(review, "Add a file", plan)
    assert run(repo, "status", "--porcelain").decode() == "?? added.txt\n"
    assert log(repo, "--format=%s") == "base\n"


@pytest.mark.parametrize("text", ["", "   \n\n  ", "\n"])
def test_empty_messages_are_refused(text):
    with pytest.raises(CommitError, match="Commit message missing"):
        commit_message(text)


def test_message_is_normalized():
    assert commit_message("\r\n Subject  \r\n\r\nBody\r\n\r\n") == " Subject\n\nBody\n"


@pytest.fixture
def remote(tmp_path, repo):
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    run(repo, "remote", "add", "origin", str(bare))
    branch = run(repo, "symbolic-ref", "--short", "HEAD").decode().strip()
    run(repo, "push", "-q", "-u", "origin", branch)
    return bare, branch


def test_push_sends_the_commit_to_its_upstream(engine, repo, patch, remote):
    bare, branch = remote
    review = applied(engine, repo, patch.data)
    plan = engine.commit_plan(review)
    assert plan.upstream == f"origin/{branch}"
    committed = engine.commit(review, "Return two", plan)
    pushed = engine.push(repo)
    assert pushed.upstream == f"origin/{branch}"
    remote_head = subprocess.run(
        ["git", "--git-dir", str(bare), "rev-parse", branch], capture_output=True, check=True
    )
    assert remote_head.stdout.decode().strip() == committed.oid


def test_push_without_upstream_or_behind_remote_explains_the_next_step(
    engine, repo, patch, remote, tmp_path
):
    bare, branch = remote
    other = tmp_path / "other clone"
    subprocess.run(["git", "clone", "-q", str(bare), str(other)], check=True)
    run(other, "config", "user.name", "Other")
    run(other, "config", "user.email", "other@example.invalid")
    (other / "other.txt").write_text("remote work\n")
    run(other, "add", ".")
    run(other, "commit", "-qm", "remote work")
    run(other, "push", "-q")
    review = applied(engine, repo, patch.data)
    engine.commit(review, "Return two", engine.commit_plan(review))
    with pytest.raises(CommitError, match="Pull in your Git program"):
        engine.push(repo)
    run(repo, "checkout", "-q", "-b", "topic")
    with pytest.raises(CommitError, match="No upstream branch"):
        engine.push(repo)


def test_applied_patch_can_be_picked_up_without_writing(engine, repo, patch):
    original = (repo / "hello.cpp").read_bytes()
    engine.apply(engine.review(repo, patch))
    applied = (repo / "hello.cpp").read_bytes()
    index = (repo / ".git" / "index").read_bytes()
    with pytest.raises(AlreadyApplied):
        engine.review(repo, patch)
    review, plan, committed = engine.pick_up(repo, patch)
    assert not committed
    assert review.before[0].content == original
    assert review.after[0].content == applied
    assert review.dirty == ()
    assert plan.paths == ("hello.cpp",)
    assert (repo / "hello.cpp").read_bytes() == applied
    assert (repo / ".git" / "index").read_bytes() == index
    engine.commit(review, "Return two", plan)
    assert engine.pick_up(repo, patch)[2]


@pytest.mark.parametrize("autocrlf", ["false", "true"])
def test_picked_up_patch_reports_other_edits(engine, repo, autocrlf):
    run(repo, "config", "core.autocrlf", autocrlf)
    end = b"\r\n" if autocrlf == "true" else b"\n"
    text = b"".join(b"line %d" % n + end for n in range(30))
    (repo / "long.txt").write_bytes(text)
    (repo / "plain.txt").write_bytes(b"one" + end)
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "files")
    (repo / "long.txt").write_bytes(text.replace(b"line 2" + end, b"changed" + end))
    (repo / "plain.txt").write_bytes(b"two" + end)
    (repo / "new.txt").write_bytes(b"new" + end)
    run(repo, "add", "-N", "new.txt")
    patch = Patch.parse(run(repo, "diff", "--binary", "--full-index"), "long.patch")
    run(repo, "reset", "-q")
    review, plan, committed = engine.pick_up(repo, patch)
    assert not committed
    assert review.dirty == ()
    assert set(plan.paths) == {"long.txt", "plain.txt", "new.txt"}
    changed = (repo / "long.txt").read_bytes().replace(b"line 25", b"mine")
    (repo / "long.txt").write_bytes(changed)
    review, plan, _ = engine.pick_up(repo, patch)
    assert review.dirty == ("long.txt",)
    assert "long.txt" in plan.warnings[0]


def test_progress_sees_edited_and_partial_commits(engine, repo, remote):
    def change():
        (repo / "hello.cpp").write_text("int main() {\n    return 2;\n}\n")
        (repo / "added.txt").write_text("new\n")

    review = applied(engine, repo, make_patch(repo, change))
    assert engine.progress(review, False).commit is None
    (repo / "hello.cpp").write_text("int main() {\n    return 3;\n}\n")
    run(repo, "commit", "-qam", "Edited first")
    partly = engine.progress(review, False)
    assert partly.commit is None
    assert partly.left == 1
    run(repo, "add", "added.txt")
    run(repo, "commit", "-qm", "The rest")
    whole = engine.progress(review, False)
    assert whole.commit.subject == "The rest"
    assert whole.ahead == 2
    run(repo, "push", "-q")
    assert engine.progress(review, True).ahead == 0
