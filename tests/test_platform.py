"""Platform helpers that can be checked on any OS."""

import os
import stat
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from patch2repo import integration
from patch2repo.desktop import resolve_editor, split_command
from patch2repo.engine import Engine, is_link
from patch2repo.git import Git, git_candidates
from patch2repo.patch import Patch, PatchError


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
    assert not is_link(info())
    assert not is_link(info(attributes=0x400, tag=0x9000001A))
    assert not is_link(info(attributes=0x400, tag=0x80000013))
    assert is_link(info(attributes=0x400, tag=0xA0000003))
    assert is_link(info(attributes=0x400, tag=0xA000000C))
    assert is_link(info(attributes=0x400))
    assert is_link(info(mode=stat.S_IFLNK))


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
        (folder / name / "patch2repo").mkdir(parents=True)
    command = f'"{folder / registered / "Patch2Repo.exe"}" -- "%1"'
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


def test_saved_editor_path_wins_and_missing_editor_names_it(tmp_path, monkeypatch):
    from patch2repo import desktop

    program = tmp_path / "Notepad++" / "notepad++.exe"
    program.parent.mkdir()
    program.write_text("")
    monkeypatch.setattr(desktop, "detect", lambda key: None)
    editor = resolve_editor("notepadpp", paths={"notepadpp": str(program)})
    assert editor.executable == str(program)
    assert editor.command(tmp_path / "a.cpp", 12) == [str(program), "-n12", str(tmp_path / "a.cpp")]
    assert resolve_editor("notepadpp", paths={"notepadpp": str(tmp_path / "gone.exe")}) is None
    assert "Notepad++ was not found" in desktop.missing_editor_message("notepadpp")
    assert resolve_editor("auto", paths={"notepadpp": str(program)}).key == "notepadpp"


def test_notepadpp_is_found_on_path_and_registry_values_are_cleaned(tmp_path, monkeypatch):
    from patch2repo import desktop

    program = tmp_path / "bin" / "notepad++.exe"
    program.parent.mkdir()
    program.write_text("")
    monkeypatch.setattr(
        desktop.shutil, "which", lambda name: str(program) if name == "notepad++" else None
    )
    monkeypatch.setattr(desktop, "_program_dirs", lambda: [])
    assert desktop._find_notepadpp() == str(program)
    assert desktop._clean_path('"C:\\Program Files\\Notepad++\\notepad++.exe",0') == (
        "C:\\Program Files\\Notepad++\\notepad++.exe"
    )
    assert desktop._clean_path("C:\\Tools\\npp\\notepad++.exe,0") == "C:\\Tools\\npp\\notepad++.exe"
    found = desktop._executables(["C:/Tools/npp", "C:/Tools/npp/uninstall.exe"], "notepad++.exe")
    assert [p.as_posix() for p in found] == ["C:/Tools/npp/notepad++.exe"]


def test_menu_verbs_cover_files_archives_and_folders():
    keys = {kind: [v.key for v in integration.verbs(kind)] for kind in integration.KINDS}
    assert [k.split("\\")[-3] for k in keys["files"]] == [".patch", ".diff", ".mpatch"]
    assert keys["archives"][0].endswith(r"SystemFileAssociations\.zip\shell\Patch2Repo")
    assert keys["folders"] == [
        r"Software\Classes\Directory\shell\Patch2Repo",
        r"Software\Classes\Directory\Background\shell\Patch2Repo",
    ]
    assert [v.placeholder for v in integration.verbs("folders")] == ["%1", "%V"]
    assert all(r"\PatchToRepo" in v.key for v in integration.legacy_verbs())
    assert integration.normalize_kinds(["folders", "files", "bogus"]) == ("files", "folders")
    assert integration.launch_command(["C:\\app.exe"], "%V") == 'C:\\app.exe -- "%V"'
