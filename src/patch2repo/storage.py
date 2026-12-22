"""Transactional preferences, repository history and process coordination."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .patch import PatchError

DATA_VARIABLES = ("PATCH2REPO_DATA", "PATCHTOREPO_DATA")


def _base_directory() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share"))


def data_override() -> Path | None:
    value = next((os.environ[name] for name in DATA_VARIABLES if os.environ.get(name)), "")
    return Path(value).expanduser().resolve() if value else None


def data_directory() -> Path:
    return data_override() or _base_directory() / (
        "Patch2Repo" if os.name == "nt" else "patch2repo"
    )


def legacy_directory() -> Path:
    """Where versions before 1.2 kept settings and recovery copies."""
    return _base_directory() / ("PatchToRepo" if os.name == "nt" else "patch-to-repo")


def path_key(path: Path | str) -> str:
    return os.path.normcase(str(Path(path).resolve()))


class Store:
    def __init__(self, folder: Path | None = None):
        self.folder = folder or data_directory()
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.database = self.folder / "preferences.sqlite3"
        self.recovered: Path | None = None
        self.migrated: Path | None = None
        self.migration_error = ""
        if folder is None and data_override() is None:
            self._migrate(legacy_directory())
        try:
            self._create()
        except sqlite3.DatabaseError as exc:
            if isinstance(exc, sqlite3.OperationalError):
                raise
            # a damaged file is set aside, never deleted, so it can still be inspected
            import time

            self.recovered = self.database.with_name(
                f"preferences.damaged-{time.strftime('%Y%m%d-%H%M%S')}.sqlite3"
            )
            self.database.replace(self.recovered)
            self._create()

    def _migrate(self, legacy: Path) -> None:
        """Copy settings and move recovery copies from the Patch to Repo folder once."""
        old = legacy / "preferences.sqlite3"
        if self.database.exists() or not old.is_file() or path_key(legacy) == path_key(self.folder):
            return
        staging = self.database.with_name("preferences.migrating.sqlite3")
        try:
            staging.unlink(missing_ok=True)
            source = sqlite3.connect(old, timeout=5)
            target = sqlite3.connect(staging)
            try:
                source.backup(target)
            finally:
                target.close()
                source.close()
            os.replace(staging, self.database)
            backups = legacy / "backups"
            if backups.is_dir() and not (self.folder / "backups").exists():
                shutil.move(str(backups), str(self.folder / "backups"))
            self.migrated = legacy
        except (OSError, sqlite3.Error) as exc:
            staging.unlink(missing_ok=True)
            self.migration_error = f"Settings from {legacy} could not be moved: {exc}"
            logging.getLogger("patch2repo").warning(self.migration_error)

    def _create(self) -> None:
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS repositories (
                    path_key TEXT PRIMARY KEY, path TEXT NOT NULL, used REAL NOT NULL
                );
            """)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.database, timeout=5)
        try:
            with db:
                yield db
        finally:
            db.close()

    def get(self, key: str, default: Any = None) -> Any:
        with self.connect() as db:
            row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set(self, key: str, value: Any) -> None:
        self.set_many({key: value})

    def set_many(self, values: dict[str, Any]) -> None:
        rows = [(key, json.dumps(value)) for key, value in values.items()]
        with self.connect() as db:
            db.executemany("INSERT OR REPLACE INTO settings VALUES (?, ?)", rows)

    def repos(self) -> list[str]:
        with self.connect() as db:
            return [
                r[0] for r in db.execute("SELECT path FROM repositories ORDER BY used DESC, path")
            ]

    def remember(self, path: Path | str) -> None:
        import time

        resolved = Path(path).resolve()
        with self.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO repositories VALUES (?, ?, ?)",
                (path_key(resolved), str(resolved), time.time()),
            )
            db.execute(
                "DELETE FROM repositories WHERE path_key NOT IN "
                "(SELECT path_key FROM repositories ORDER BY used DESC LIMIT 50)"
            )

    def forget(self, path: Path | str) -> None:
        with self.connect() as db:
            db.execute("DELETE FROM repositories WHERE path_key=?", (path_key(path),))

    def import_legacy(self) -> int:
        if os.name != "nt" or self.get("legacy_imported", False):
            return 0
        import winreg

        repos: list[str] = []
        git = ""
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\PatchToRepo",
                0,
                winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
            ) as key:
                try:
                    value, _ = winreg.QueryValueEx(key, "RecentRepos")
                    repos = value if isinstance(value, list) else value.splitlines()
                except FileNotFoundError:
                    pass
                try:
                    git, _ = winreg.QueryValueEx(key, "GitExe")
                except FileNotFoundError:
                    pass
        except FileNotFoundError:
            pass
        for repo in reversed(repos[:50]):
            if isinstance(repo, str) and Path(repo).is_absolute():
                self.remember(repo)
        if isinstance(git, str) and git and not self.get("git"):
            self.set("git", git)
        self.set("legacy_imported", True)
        return len(repos)


@contextmanager
def repository_lock(folder: Path, root: Path):
    """OS-held lock: automatically released if a process dies."""
    lock_dir = folder / "locks"
    lock_dir.mkdir(parents=True, exist_ok=True)
    name = hashlib.sha256(path_key(root).encode("utf-8")).hexdigest() + ".lock"
    with (lock_dir / name).open("a+b") as stream:
        stream.seek(0, os.SEEK_END)
        if not stream.tell():
            stream.write(b"\0")
            stream.flush()
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise PatchError("Another Patch2Repo window is writing to this repository.") from exc
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)
