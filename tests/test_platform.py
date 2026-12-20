"""Platform helpers that can be checked on any OS."""

import os
import stat
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from patchtorepo import integration
from patchtorepo.desktop import resolve_editor, split_command
from patchtorepo.engine import Engine, _is_link
from patchtorepo.git import Git, git_candidates
from patchtorepo.patch import Patch, PatchError


def test_split_command_keeps_quoted_paths_together():
    assert split_command('"C:\\Program Files\\Ed\\ed.exe" -n{line}  "{file}"') == [
        "C:\\Program Files\\Ed\\ed.exe",
        "-n{line}",
        "{file}",
    ]
    assert split_command('""') == [""]
    with pytest.raises(ValueError):
        split_command('"unterminated')


def test_custom_editor_appends_file_and_rejects_batch_files(tmp_path):
    editor = resolve_editor("custom", '"C:\\Tools\\ed.exe" --wait')
    assert editor.command(tmp_path / "a b.cpp", 7) == [
        "C:\\Tools\\ed.exe",
        "--wait",
        str(tmp_path / "a b.cpp"),
    ]
    with_line = resolve_editor("custom", "ed.exe +{line} {file}")
    assert with_line.command(Path("x.py"), 0) == ["ed.exe", "+1", "x.py"]
    with pytest.raises(ValueError, match="batch"):
        resolve_editor("custom", "open.cmd {file}")
    assert resolve_editor("custom", "   ") is None


def test_registered_command_paths_exclude_placeholder():
    command = integration.launch_command(["C:\\Py thon\\pythonw.exe", "C:\\app\\launch.pyw"])
    assert integration.command_paths(command) == ["C:\\Py thon\\pythonw.exe", "C:\\app\\launch.pyw"]


def info(mode=stat.S_IFREG, attributes=0, tag=0):
    return SimpleNamespace(st_mode=mode, st_file_attributes=attributes, st_reparse_tag=tag)


def test_cloud_placeholders_are_files_but_junctions_are_links():
    assert not _is_link(info())
    assert not _is_link(info(attributes=0x400, tag=0x9000001A))
    assert not _is_link(info(attributes=0x400, tag=0x80000013))
    assert _is_link(info(attributes=0x400, tag=0xA0000003))
    assert _is_link(info(attributes=0x400, tag=0xA000000C))
    assert _is_link(info(attributes=0x400))
    assert _is_link(info(mode=stat.S_IFLNK))


@pytest.mark.skipif(os.name == "nt", reason="exercises the PATH-only branch")
def test_git_candidates_respect_saved_choice_and_path(tmp_path):
    fake = tmp_path / "bin" / "git"
    fake.parent.mkdir()
    fake.write_text("#!/bin/sh\n")
    fake.chmod(0o755)
    found = git_candidates("/opt/custom/git", {"PATH": str(fake.parent)})
    assert found[0] == "/opt/custom/git"
    assert str(fake) in found


def test_prune_keeps_registered_running_and_requested_copies(tmp_path, monkeypatch):
    folder = tmp_path / "applications"
    old, other, registered, keep = (uuid.uuid4().hex for _ in range(4))
    for name in (old, other, registered, keep):
        (folder / name / "patchtorepo").mkdir(parents=True)
    command = f'"{folder / registered / "PatchToRepo.exe"}" -- "%1"'
    monkeypatch.setattr(integration, "registered_command", lambda extension=".patch": command)
    assert integration.prune_installations(tmp_path, {folder / keep}) == []
    removed = integration.prune_installations(tmp_path, {folder / keep}, min_age=0)
    assert sorted(p.name for p in removed) == sorted([old, other])
    assert sorted(p.name for p in folder.iterdir()) == sorted([registered, keep])
    assert integration.prune_installations(tmp_path / "missing") == []


def test_conflict_explains_line_ending_mismatch(repo, tmp_path):
    (repo / "hello.cpp").write_bytes(b"int main() {\r\n    return 1;\r\n}\r\n")
    patch = Patch.parse(
        b"diff --git a/hello.cpp b/hello.cpp\n--- a/hello.cpp\n+++ b/hello.cpp\n"
        b"@@ -1,3 +1,3 @@\n int main() {\n-    return 1;\n+    return 2;\n }\n"
    )
    engine = Engine(Git(), tmp_path / "data")
    with pytest.raises(PatchError, match="line endings"):
        engine.review(repo, patch)
    assert (repo / "hello.cpp").read_bytes().count(b"\r\n") == 3


def test_scan_keeps_saved_spelling_and_drops_duplicates(engine, repo, patch, tmp_path):
    missing = tmp_path / "Gone Repo"
    results = engine.detect([str(repo), str(repo / "."), str(missing)], patch)
    assert len(results) == 2
    blocked = next(c for c in results if c.status == "blocked")
    assert str(blocked.root) == str(missing)
