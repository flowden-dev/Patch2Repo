from concurrent.futures import ThreadPoolExecutor

from patch2repo.integration import launch_command
from patch2repo.storage import Store
from patch2repo.util import atomic_write


def test_saved_history_is_unique_and_forget_preserves_repository(tmp_path):
    store = Store(tmp_path / "prefs")
    repo = tmp_path / "repo"
    repo.mkdir()
    file = repo / "important.txt"
    file.write_text("keep")
    store.remember(repo)
    store.remember(repo / ".")
    assert store.repos() == [str(repo)]
    store.forget(repo)
    assert store.repos() == []
    assert file.read_text() == "keep"


def test_concurrent_settings_writes_do_not_lose_other_keys(tmp_path):
    store = Store(tmp_path / "prefs")
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda i: store.set(f"key{i}", i), range(30)))
    assert all(store.get(f"key{i}") == i for i in range(30))


def test_atomic_save_replaces_complete_file(tmp_path):
    path = tmp_path / "patch.patch"
    path.write_bytes(b"old")
    atomic_write(path, b"new")
    assert path.read_bytes() == b"new"
    assert list(tmp_path.iterdir()) == [path]


def test_explorer_command_quotes_placeholder_and_paths():
    result = launch_command(
        [r"C:\Program Files\Python\pythonw.exe", r"C:\Tools & Stuff\launch.pyw"]
    )
    assert (
        result == '"C:\\Program Files\\Python\\pythonw.exe" "C:\\Tools & Stuff\\launch.pyw" -- "%1"'
    )


def test_conflicting_setup_modes_are_rejected_before_any_actions(tmp_path):
    import os
    import subprocess
    import sys
    from pathlib import Path

    env = os.environ.copy()
    env["PATCH2REPO_DATA"] = str(tmp_path / "never-created")
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "src")
    result = subprocess.run(
        [sys.executable, "-m", "patch2repo", "--smoke-test", "--install-menu"],
        env=env,
        capture_output=True,
        timeout=10,
    )
    assert result.returncode == 2
    assert not (tmp_path / "never-created").exists()


def test_damaged_preferences_are_set_aside(tmp_path):
    folder = tmp_path / "prefs"
    folder.mkdir()
    (folder / "preferences.sqlite3").write_bytes(b"this is not a database" * 100)
    store = Store(folder)
    assert store.recovered and store.recovered.read_bytes().startswith(b"this is not")
    store.remember(tmp_path)
    assert store.repos() == [str(tmp_path.resolve())]


def test_settings_and_recovery_copies_move_from_the_old_folder(tmp_path, monkeypatch):
    import patch2repo.storage as storage

    for name in storage.DATA_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    legacy = storage.legacy_directory()
    old = Store(legacy)
    old.set("git", "C:/Git/cmd/git.exe")
    old.remember(tmp_path)
    (legacy / "backups").mkdir()
    (legacy / "backups" / "copy.zip").write_bytes(b"zip")
    store = Store()
    assert store.folder == storage.data_directory() != legacy
    assert store.migrated == legacy
    assert store.get("git") == "C:/Git/cmd/git.exe"
    assert store.repos() == [str(tmp_path)]
    assert (store.folder / "backups" / "copy.zip").read_bytes() == b"zip"
    assert (legacy / "preferences.sqlite3").is_file()
    again = Store()
    assert again.migrated is None
    store.set("git", "new")
    assert Store().get("git") == "new"


def test_data_override_skips_migration(tmp_path, monkeypatch):
    import patch2repo.storage as storage

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    Store(storage.legacy_directory()).set("git", "old")
    monkeypatch.setenv("PATCH2REPO_DATA", str(tmp_path / "isolated"))
    store = Store()
    assert store.folder == tmp_path / "isolated"
    assert store.get("git") is None
    assert store.migrated is None
