import json
import os
import stat
import time
import zipfile

import pytest
from conftest import run

from patch2repo.engine import UndoError, read_recovery
from patch2repo.history import fate, when_text
from patch2repo.patch import Patch, PatchError
from patch2repo.storage import HistoryEntry, Store


def make_patch(repo, changes, name="p.patch"):
    """A patch from {path: bytes or None}, leaving the repository as it was."""
    for path, content in changes.items():
        target = repo / path
        if content is None:
            target.unlink()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
    run(repo, "add", "-A")
    raw = run(repo, "diff", "--cached", "--binary", "-M")
    run(repo, "reset", "-q", "--hard")
    return Patch.parse(raw, name)


@pytest.fixture
def applied(repo, engine):
    (repo / "old.bin").write_bytes(b"\0\1\2" * 50)
    (repo / "windows.txt").write_bytes(b"one\r\ntwo\r\n")
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "more")
    patch = make_patch(
        repo,
        {
            "hello.cpp": b"int main() {\n    return 2;\n}\n",
            "old.bin": None,
            "windows.txt": b"one\r\n2\r\n",
            "new folder/deep/added.cpp": b"int added;\n",
        },
    )
    before = {p: (repo / p).read_bytes() for p in ("hello.cpp", "old.bin", "windows.txt")}
    result = engine.apply(engine.review(repo, patch))
    assert result.verified
    return patch, result.backup, before


def test_undo_restores_every_kind_of_change(repo, engine, applied):
    _, backup, before = applied
    assert (repo / "new folder/deep/added.cpp").exists()
    saved = engine.undo(backup)
    assert saved.root == repo
    for path, content in before.items():
        assert (repo / path).read_bytes() == content
    assert not (repo / "new folder").exists()
    assert not run(repo, "status", "--porcelain")
    assert not list(repo.rglob("*.tmp"))
    with pytest.raises(UndoError, match="already undone"):
        engine.undo(backup)


def test_undo_keeps_other_files_in_a_new_folder(repo, engine, applied):
    (repo / "new folder/mine.txt").write_text("mine")
    engine.undo(applied[1])
    assert (repo / "new folder/mine.txt").read_text() == "mine"
    assert not (repo / "new folder/deep").exists()


@pytest.mark.parametrize("change", ["edit", "delete", "recreate"])
def test_undo_refuses_when_a_file_changed_since(repo, engine, applied, change):
    if change == "edit":
        (repo / "hello.cpp").write_bytes(b"int main() {\n    return 3;\n}\n")
    elif change == "delete":
        (repo / "new folder/deep/added.cpp").unlink()
    else:
        (repo / "old.bin").write_bytes(b"new")
    state = {p: p.read_bytes() for p in repo.rglob("*") if p.is_file() and ".git" not in p.parts}
    with pytest.raises(UndoError, match="changed since"):
        engine.undo(applied[1])
    assert state == {p: p.read_bytes() for p in state}


def test_undo_refuses_after_a_commit(repo, engine, applied):
    run(repo, "add", "-A")
    run(repo, "commit", "-qm", "two")
    with pytest.raises(UndoError, match="already committed"):
        engine.undo(applied[1])


def test_undo_refuses_staged_files_but_not_a_commit_of_others(repo, engine, applied):
    (repo / "other.txt").write_text("other")
    run(repo, "add", "other.txt")
    run(repo, "commit", "-qm", "other")
    run(repo, "add", "hello.cpp")
    with pytest.raises(UndoError, match=r"hello.cpp is staged"):
        engine.undo(applied[1])
    run(repo, "reset", "-q")
    engine.undo(applied[1])
    assert not run(repo, "status", "--porcelain")


def test_undo_refuses_on_another_branch(repo, engine, applied):
    run(repo, "switch", "-qc", "side")
    with pytest.raises(UndoError, match="on side now"):
        engine.undo(applied[1])


def test_undo_in_a_repository_without_commits(tmp_path, engine):
    folder = tmp_path / "fresh"
    folder.mkdir()
    run(folder, "init", "-q")
    raw = (
        b"diff --git a/a.cpp b/a.cpp\nnew file mode 100644\n--- /dev/null\n"
        b"+++ b/a.cpp\n@@ -0,0 +1 @@\n+int a;\n"
    )
    result = engine.apply(engine.review(folder, Patch.parse(raw, "a.patch")))
    engine.undo(result.backup)
    assert not (folder / "a.cpp").exists()


def test_failed_undo_puts_the_result_back(repo, engine, applied, monkeypatch):
    state = {p: p.read_bytes() for p in repo.rglob("*") if p.is_file() and ".git" not in p.parts}
    replace, calls = os.replace, []

    def failing(source, target):
        calls.append(target)
        if len(calls) == 2:
            raise PermissionError("file is in use")
        return replace(source, target)

    monkeypatch.setattr("patch2repo.engine.os.replace", failing)
    with pytest.raises(UndoError, match="Undo failed, nothing changed"):
        engine.undo(applied[1])
    now = {p: p.read_bytes() for p in repo.rglob("*") if p.is_file() and ".git" not in p.parts}
    assert now == state


@pytest.mark.skipif(os.name == "nt", reason="needs file modes")
def test_undo_restores_the_file_mode(repo, engine):
    script = repo / "run.sh"
    script.write_text("echo 1\n")
    script.chmod(0o755)
    run(repo, "add", ".")
    run(repo, "commit", "-qm", "script")
    script.write_text("echo 2\n")
    raw = run(repo, "diff", "--binary")
    run(repo, "checkout", "--", ".")
    result = engine.apply(engine.review(repo, Patch.parse(raw, "p.patch")))
    engine.undo(result.backup)
    assert stat.S_IMODE(script.stat().st_mode) & 0o111
    assert not run(repo, "status", "--porcelain")


def test_recovery_copies_of_earlier_versions_can_be_undone(repo, engine, applied, tmp_path):
    old = tmp_path / "old.zip"
    with zipfile.ZipFile(applied[1]) as source, zipfile.ZipFile(old, "w") as target:
        for info in source.infolist():
            data = source.read(info)
            if info.filename == "manifest.json":
                manifest = json.loads(data)
                for key in ("branch", "head", "staged"):
                    del manifest[key]
                data = json.dumps(manifest).encode()
            target.writestr(info.filename, data)
    assert not read_recovery(old).known
    engine.undo(old)
    assert not run(repo, "status", "--porcelain")


def test_damaged_or_missing_recovery_copies(engine, applied, tmp_path):
    with pytest.raises(UndoError, match="no longer exists"):
        engine.undo(tmp_path / "missing.zip")
    broken = tmp_path / "broken.zip"
    broken.write_bytes(b"not a zip")
    with pytest.raises(UndoError, match="could not be read"):
        engine.undo(broken)
    changed = tmp_path / "changed.zip"
    with zipfile.ZipFile(applied[1]) as source, zipfile.ZipFile(changed, "w") as target:
        for info in source.infolist():
            data = source.read(info)
            if b"return 1" in data and info.filename != "reviewed.patch":
                data = data.replace(b"return 1", b"return 9")
            target.writestr(info.filename, data)
    with pytest.raises(UndoError, match="damaged"):
        engine.undo(changed)


def test_recovery_copy_cannot_write_outside_the_repository(repo, engine, applied, tmp_path):
    evil = tmp_path / "evil.zip"
    with zipfile.ZipFile(applied[1]) as source, zipfile.ZipFile(evil, "w") as target:
        for info in source.infolist():
            data = source.read(info)
            if info.filename == "manifest.json":
                data = data.replace(b'"hello.cpp"', b'"../outside.cpp"')
            target.writestr(info.filename, data)
    with pytest.raises(PatchError):
        engine.undo(evil)
    assert not (repo.parent / "outside.cpp").exists()


def test_commit_made_elsewhere_is_found(repo, engine, applied):
    patch, _, _ = applied
    since = time.time() - 60
    assert engine.find_commit(repo, patch, since) is None
    (repo / "other.txt").write_text("other")
    run(repo, "add", "other.txt")
    run(repo, "commit", "-qm", "unrelated")
    assert engine.find_commit(repo, patch, since) is None
    run(repo, "add", "-A")
    run(repo, "commit", "-qm", "the patch")
    (repo / "hello.cpp").write_bytes(b"int main() {\n    return 5;\n}\n")
    run(repo, "commit", "-qam", "later work")
    found = engine.find_commit(repo, patch, since)
    assert found.subject == "the patch"
    assert not engine.is_pushed(repo, found.oid)


def test_history_is_saved_updated_and_searched(tmp_path):
    store = Store(tmp_path)
    first = store.add_history(HistoryEntry(10, "a.patch", "/r/hub", files=("src/a.cpp",)))
    second = store.add_history(
        HistoryEntry(20, "b.patch", "/r/tool", title="Faster start", branch="main", added=3)
    )
    store.update_history(first, commit_id="abc123", subject="Fix the hub", pushed=True)
    store.update_history(second, undone=True)
    newest, oldest = Store(tmp_path).history()
    assert (newest.id, newest.undone, newest.pushed) == (second, True, False)
    assert (oldest.commit_id, oldest.files, oldest.pushed) == ("abc123", ("src/a.cpp",), True)
    assert oldest.matches(["hub", "abc"])
    assert oldest.matches(["a.cpp"])
    assert newest.matches(["faster"])
    assert not newest.matches(["faster", "hub"])
    with pytest.raises(ValueError, match="Unknown"):
        store.update_history(first, patch="x")
    assert fate(newest) != fate(oldest)


def test_history_has_a_limit(tmp_path, monkeypatch):
    monkeypatch.setattr("patch2repo.storage.HISTORY_LIMIT", 3)
    store = Store(tmp_path)
    for i in range(6):
        store.add_history(HistoryEntry(i, f"{i}.patch", "/r"))
    assert [e.patch for e in store.history()] == ["5.patch", "4.patch", "3.patch"]


def test_history_starts_with_the_recovery_copies_of_earlier_versions(repo, engine, applied):
    store = Store(engine.data_dir)
    (engine.data_dir / "backups" / "broken.zip").write_bytes(b"no")
    assert store.import_backups() == 1
    assert store.import_backups() == 0
    entry = store.history()[0]
    assert entry.patch == "p.patch"
    assert entry.repository == str(repo)
    assert abs(entry.applied - time.time()) < 120
    assert "hello.cpp" in entry.files


def test_remarks_are_kept_per_patch(tmp_path):
    store = Store(tmp_path)
    store.save_remarks("one", [{"path": "a"}])
    assert store.remarks("one") == [{"path": "a"}]
    assert store.remarks("two") == []
    store.save_remarks("one", [])
    assert store.remarks("one") == []


def test_times_are_readable():
    from datetime import datetime

    now = datetime(2026, 12, 25, 15, 0)
    assert when_text(datetime(2026, 12, 25, 9, 5).timestamp(), now) == "Today 09:05"
    assert when_text(datetime(2026, 12, 24, 9, 5).timestamp(), now) == "Yesterday 09:05"
    assert "2025" in when_text(datetime(2025, 3, 2, 9, 5).timestamp(), now)
