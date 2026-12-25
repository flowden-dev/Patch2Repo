"""Transactional preferences, repository history and process coordination."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import sqlite3
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, fields
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import cancel
from .patch import PatchError

HISTORY_LIMIT = 5000
HISTORY_FILES = 400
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
    return _path_key(str(path))


@lru_cache(maxsize=1024)
def _path_key(path: str) -> str:
    # asked all the time by the window, and looking at the disk for it is slow on Windows
    return os.path.normcase(str(Path(path).resolve()))


@dataclass(frozen=True)
class HistoryEntry:
    """One applied patch and what became of it."""

    applied: float
    patch: str
    repository: str
    id: int = 0
    title: str = ""
    branch: str = ""
    files: tuple[str, ...] = ()
    added: int = 0
    removed: int = 0
    backup: str = ""
    commit_id: str = ""
    subject: str = ""
    pushed: bool = False
    undone: bool = False

    def matches(self, words: list[str]) -> bool:
        """Every search word occurs somewhere in the entry."""
        text = "\n".join(
            (
                self.patch,
                self.title,
                self.repository,
                self.branch,
                self.commit_id,
                self.subject,
                *self.files,
            )
        ).casefold()
        return all(word in text for word in words)


def _from_backup(file: Path) -> HistoryEntry | None:
    from .patch import Patch

    try:
        with zipfile.ZipFile(file) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            patch = Patch.parse(archive.read("reviewed.patch"), str(manifest["patch"]))
            when = datetime.strptime(manifest["created_utc"], "%Y%m%dT%H%M%SZ")
            return HistoryEntry(
                when.replace(tzinfo=UTC).timestamp(),
                patch.name,
                str(manifest["repo"]),
                branch=str(manifest.get("branch", "")),
                files=tuple(change.path for change in patch.files),
                added=sum(change.added for change in patch.files),
                removed=sum(change.removed for change in patch.files),
                backup=str(file),
            )
    except (OSError, KeyError, TypeError, ValueError, zipfile.BadZipFile) as exc:
        logging.getLogger("patch2repo").info("History from %s: %s", file.name, exc)
        return None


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
                CREATE TABLE IF NOT EXISTS history (
                    id INTEGER PRIMARY KEY, applied REAL NOT NULL, patch TEXT NOT NULL,
                    title TEXT NOT NULL DEFAULT '', repository TEXT NOT NULL,
                    branch TEXT NOT NULL DEFAULT '', files TEXT NOT NULL DEFAULT '[]',
                    added INTEGER NOT NULL DEFAULT 0, removed INTEGER NOT NULL DEFAULT 0,
                    backup TEXT NOT NULL DEFAULT '', commit_id TEXT NOT NULL DEFAULT '',
                    subject TEXT NOT NULL DEFAULT '', pushed INTEGER NOT NULL DEFAULT 0,
                    undone INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS remarks (
                    digest TEXT PRIMARY KEY, data TEXT NOT NULL, used REAL NOT NULL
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

    # applied patches

    def add_history(self, entry: HistoryEntry) -> int:
        with self.connect() as db:
            number = self._insert(db, entry)
            db.execute(
                "DELETE FROM history WHERE id NOT IN "
                "(SELECT id FROM history ORDER BY applied DESC LIMIT ?)",
                (HISTORY_LIMIT,),
            )
        return number

    @staticmethod
    def _insert(db, entry: HistoryEntry) -> int:
        row = asdict(entry)
        del row["id"]
        row["files"] = json.dumps(list(entry.files[:HISTORY_FILES]))
        names = ", ".join(row)
        marks = ", ".join("?" for _ in row)
        return db.execute(
            f"INSERT INTO history ({names}) VALUES ({marks})", tuple(row.values())
        ).lastrowid

    def update_history(self, number: int, **changes) -> None:
        if unknown := set(changes) - {"commit_id", "subject", "pushed", "undone"}:
            raise ValueError(f"Unknown history fields: {unknown}")
        names = ", ".join(f"{name}=?" for name in changes)
        with self.connect() as db:
            db.execute(f"UPDATE history SET {names} WHERE id=?", (*changes.values(), number))

    def history(self) -> list[HistoryEntry]:
        """Applied patches, newest first."""
        names = [item.name for item in fields(HistoryEntry)]
        with self.connect() as db:
            rows = db.execute(
                f"SELECT {', '.join(names)} FROM history ORDER BY applied DESC, id DESC"
            ).fetchall()
        found = []
        for row in rows:
            values = dict(zip(names, row, strict=True))
            try:
                values["files"] = tuple(json.loads(values["files"]))
            except (TypeError, ValueError):
                values["files"] = ()
            values["pushed"], values["undone"] = bool(values["pushed"]), bool(values["undone"])
            found.append(HistoryEntry(**values))
        return found

    def backups_imported(self) -> bool:
        return bool(self.get("backups_imported", False))

    def import_backups(self) -> int:
        """Fill the history once from the recovery copies of earlier versions."""
        if self.backups_imported():
            return 0
        with self.connect() as db:
            known = {row[0] for row in db.execute("SELECT backup FROM history")}
        entries = []
        folder = self.folder / "backups"
        files = sorted(folder.glob("*.zip"), reverse=True) if folder.is_dir() else []
        for file in files[:HISTORY_LIMIT]:
            cancel.check()
            if str(file) in known:
                continue
            entry = _from_backup(file)
            if entry is not None:
                entries.append(entry)
        with self.connect() as db:
            for entry in entries:
                self._insert(db, entry)
        self.set("backups_imported", True)
        return len(entries)

    # review comments

    def remarks(self, digest: str) -> list:
        with self.connect() as db:
            row = db.execute("SELECT data FROM remarks WHERE digest=?", (digest,)).fetchone()
        try:
            return json.loads(row[0]) if row else []
        except ValueError:
            return []

    def save_remarks(self, digest: str, rows: list) -> None:
        import time

        with self.connect() as db:
            if not rows:
                db.execute("DELETE FROM remarks WHERE digest=?", (digest,))
                return
            db.execute(
                "INSERT OR REPLACE INTO remarks VALUES (?, ?, ?)",
                (digest, json.dumps(rows), time.time()),
            )
            db.execute(
                "DELETE FROM remarks WHERE digest NOT IN "
                "(SELECT digest FROM remarks ORDER BY used DESC LIMIT 300)"
            )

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
