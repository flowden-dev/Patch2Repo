"""Turn what the user opened (a patch, a ZIP bundle or a folder) into patches to review."""

from __future__ import annotations

import os
import re
import stat
import zipfile
from collections import deque
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from . import cancel
from . import notes as patch_notes
from .engine import is_link
from .notes import MAX_REPORT_BYTES, REPORT_NAME, Notes
from .patch import MAX_PATCH_BYTES, Patch, PatchError
from .storage import path_key

PATCH_SUFFIXES = (".patch", ".diff", ".mpatch")
ARCHIVE_SUFFIXES = (".zip",)
MAX_SOURCES = 30
MAX_ARCHIVE_ENTRIES = 5000
MAX_ARCHIVE_BYTES = 256 * 1024 * 1024
MAX_FOLDER_ENTRIES = 5000
MAX_FOLDER_DEPTH = 2
SKIPPED_FOLDERS = frozenset(
    name.casefold()
    for name in (
        "changed-files",
        "database-upgrades",
        "__MACOSX",
        "node_modules",
        "__pycache__",
        "venv",
        "build",
        "dist",
    )
)


@dataclass(frozen=True)
class Source:
    patch: Patch
    notes: Notes | None
    key: str
    location: str
    file: Path | None = None
    archive: Path | None = None
    member: str = ""

    @property
    def name(self) -> str:
        return self.patch.name

    @property
    def folder(self) -> Path | None:
        origin = self.file or self.archive
        return origin.parent if origin else None


@dataclass(frozen=True)
class Expanded:
    sources: tuple[Source, ...]
    warnings: tuple[str, ...] = ()


def natural_key(name: str) -> list:
    text = PurePosixPath(name.replace("\\", "/")).name.casefold()
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", text)]


def is_patch_name(name: str) -> bool:
    return name.casefold().endswith(PATCH_SUFFIXES)


def _ordered(names: list[str], report: bytes | None) -> list[str]:
    order = patch_notes.report_order(report) if report else []
    rank = {name: i for i, name in enumerate(order)}

    def key(name: str):
        base = PurePosixPath(name.replace("\\", "/")).name.casefold()
        return (rank.get(base, len(rank)), natural_key(name))

    return sorted(names, key=key)


def read_patch_file(path: Path) -> Source:
    try:
        patch = Patch.read(path)
    except FileNotFoundError as exc:
        raise PatchError(f"The patch file no longer exists: {path}") from exc
    except IsADirectoryError as exc:
        raise PatchError(f"Choose a patch file, not a folder: {path}") from exc
    except PermissionError as exc:
        raise PatchError(f"The patch file is locked or not readable: {path}") from exc
    return Source(
        patch,
        patch_notes.load(path, patch.data, patch.name),
        path_key(path),
        str(path),
        file=path,
    )


def _limit(names: list[str], warnings: list[str], origin: str) -> list[str]:
    if len(names) > MAX_SOURCES:
        warnings.append(
            f"{origin} holds {len(names)} patches. The first {MAX_SOURCES} were opened."
        )
    return names[:MAX_SOURCES]


def _from_folder(folder: Path) -> Expanded:
    found: dict[Path, list[Path]] = {}
    warnings: list[str] = []
    queue = deque([(folder, 0)])
    visited = 0
    best = MAX_FOLDER_DEPTH + 1
    while queue:
        current, depth = queue.popleft()
        if depth > best:
            break
        try:
            entries = sorted(os.scandir(current), key=lambda e: natural_key(e.name))
        except OSError as exc:
            if current == folder:
                raise PatchError(f"The folder could not be read: {exc}") from exc
            warnings.append(f"Skipped {current}: {exc.strerror or exc}")
            continue
        for entry in entries:
            cancel.check()
            visited += 1
            if visited > MAX_FOLDER_ENTRIES:
                warnings.append(
                    f"Stopped looking after {MAX_FOLDER_ENTRIES:,} entries. "
                    "Open the folder that holds the patches."
                )
                queue.clear()
                break
            try:
                info = entry.stat(follow_symlinks=False)
            except OSError:
                continue
            if is_link(info):
                continue
            if stat.S_ISDIR(info.st_mode):
                name = entry.name.casefold()
                if (
                    depth < MAX_FOLDER_DEPTH
                    and not name.startswith(".")
                    and name not in SKIPPED_FOLDERS
                ):
                    queue.append((Path(entry.path), depth + 1))
            elif stat.S_ISREG(info.st_mode) and is_patch_name(entry.name):
                found.setdefault(current, []).append(Path(entry.path))
                best = min(best, depth)
    groups = [
        group
        for directory, group in found.items()
        if len(directory.relative_to(folder).parts) == best
    ]
    if not groups:
        raise PatchError(f"No .patch, .diff or .mpatch files were found in {folder}.")
    paths: list[str] = []
    reports: dict[Path, bytes | None] = {}
    for group in groups:
        directory = group[0].parent
        report, warning = patch_notes.read_report(directory)
        if warning:
            warnings.append(warning)
        reports[directory] = report
        paths.extend(_ordered([str(p) for p in group], report))
    sources = []
    for path in _limit(paths, warnings, str(folder)):
        cancel.check()
        try:
            sources.append(read_patch_file(Path(path)))
        except PatchError as exc:
            warnings.append(f"{Path(path).name}: {exc}")
    if not sources:
        raise PatchError(warnings[-1] if warnings else f"No readable patches in {folder}.")
    return Expanded(tuple(sources), tuple(warnings))


def _member_name(info: zipfile.ZipInfo) -> str | None:
    name = info.filename.replace("\\", "/")
    parts = name.split("/")
    if (
        info.is_dir()
        or name.startswith("/")
        or re.match(r"^[A-Za-z]:", name)
        or any(part in ("", ".", "..") for part in parts)
    ):
        return None
    return name


def _read_member(archive: zipfile.ZipFile, info: zipfile.ZipInfo, limit: int) -> bytes:
    if info.flag_bits & 0x1:
        raise PatchError("it is encrypted")
    if info.file_size > limit:
        raise PatchError(f"it is larger than {limit // (1024 * 1024)} MiB")
    with archive.open(info) as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise PatchError(f"it is larger than {limit // (1024 * 1024)} MiB")
    return data


def _from_archive(path: Path) -> Expanded:
    warnings: list[str] = []
    try:
        archive = zipfile.ZipFile(path)
    except FileNotFoundError as exc:
        raise PatchError(f"The archive no longer exists: {path}") from exc
    except PermissionError as exc:
        raise PatchError(f"The archive is locked or not readable: {path}") from exc
    except (zipfile.BadZipFile, OSError) as exc:
        raise PatchError(f"{path.name} is not a readable ZIP archive: {exc}") from exc
    with archive:
        entries = archive.infolist()
        if len(entries) > MAX_ARCHIVE_ENTRIES:
            raise PatchError(f"{path.name} has more than {MAX_ARCHIVE_ENTRIES:,} entries.")
        members: dict[str, zipfile.ZipInfo] = {}
        for info in entries:
            name = _member_name(info)
            if name is None:
                continue
            parts = name.casefold().split("/")
            if any(p.startswith(".") or p in SKIPPED_FOLDERS for p in parts[:-1]):
                continue
            members.setdefault(name, info)
        candidates = [name for name in members if is_patch_name(name)]
        if not candidates:
            raise PatchError(f"No .patch, .diff or .mpatch files were found in {path.name}.")
        depth = min(name.count("/") for name in candidates)
        groups: dict[str, list[str]] = {}
        for name in candidates:
            if name.count("/") == depth:
                groups.setdefault(name.rpartition("/")[0], []).append(name)
        total = 0
        ordered: list[tuple[str, bytes | None]] = []
        for directory, names in groups.items():
            prefix = f"{directory}/" if directory else ""
            report = None
            info = next(
                (
                    i
                    for n, i in members.items()
                    if n.casefold() == f"{prefix}{REPORT_NAME}".casefold()
                ),
                None,
            )
            if info is not None:
                try:
                    report = _read_member(archive, info, MAX_REPORT_BYTES)
                    total += len(report)
                except (PatchError, zipfile.BadZipFile, OSError, EOFError) as exc:
                    warnings.append(f"{REPORT_NAME} was skipped because {exc}.")
            ordered.extend((name, report) for name in _ordered(names, report))
        sources = []
        names = _limit([name for name, _ in ordered], warnings, path.name)
        for name, report in ordered:
            cancel.check()
            if name not in names:
                continue
            short = PurePosixPath(name).name
            try:
                data = _read_member(archive, members[name], MAX_PATCH_BYTES)
                total += len(data)
                if total > MAX_ARCHIVE_BYTES:
                    warnings.append(f"Stopped reading {path.name} after 256 MiB.")
                    break
                patch = Patch.parse(data, short)
            except PatchError as exc:
                warnings.append(f"{short} was skipped because {exc}")
                continue
            except (zipfile.BadZipFile, OSError, EOFError, RuntimeError) as exc:
                warnings.append(f"{short} could not be read from {path.name}: {exc}")
                continue
            sources.append(
                Source(
                    patch,
                    patch_notes.from_report(report, data, short),
                    f"{path_key(path)}::{name.casefold()}",
                    f"{path} › {name}",
                    archive=path,
                    member=name,
                )
            )
    if not sources:
        raise PatchError(warnings[-1] if warnings else f"No readable patches in {path.name}.")
    return Expanded(tuple(sources), tuple(warnings))


def expand(path: Path) -> Expanded:
    """Read every patch behind a path. Nothing is extracted or written."""
    try:
        if path.is_dir():
            return _from_folder(path)
    except OSError as exc:
        raise PatchError(f"{path} could not be opened: {exc}") from exc
    if path.suffix.casefold() in ARCHIVE_SUFFIXES:
        return _from_archive(path)
    return Expanded((read_patch_file(path),))


def _keep_copy(data: bytes, name: str, folder: Path) -> Path:
    from datetime import datetime

    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    target = folder / f"{stamp}-{name}"
    target.write_bytes(data)
    return target


def _changed_file_members(names, prefix: str, path: str) -> list[str]:
    """The changed-files copies of one path in a delivery bundle, if it has them."""
    direct = f"{prefix}changed-files/{path}"
    if direct in names:
        return [direct]
    nested = [
        n
        for n in names
        if n.startswith(f"{prefix}changed-files/")
        and n.endswith(f"/{path}")
        and n.count("/") == direct.count("/") + 1
    ]
    return nested if len(nested) == 1 else []


def save_patch(source: Source, data: bytes, edits: dict[str, bytes], keep: Path) -> Path:
    """Write an edited patch back where it came from, after keeping the old bytes in keep.

    Copies under changed-files next to the patch are updated too, so a bundle stays
    consistent. Returns the file that was written."""
    from .util import atomic_write

    if source.file is not None:
        old = source.file.read_bytes()
        if old != source.patch.data:
            raise PatchError(
                f"{source.file.name} changed on disk since it was opened. Nothing was saved."
            )
        _keep_copy(old, source.file.name, keep)
        atomic_write(source.file, data)
        bundle = source.file.parent / "changed-files"
        for path, content in edits.items():
            target = bundle.joinpath(*path.split("/"))
            if target.is_file():
                atomic_write(target, content)
        return source.file
    if source.archive is None or not source.member:
        raise PatchError("This patch has no file to save into. Use Save copy.")
    archive = source.archive
    temporary = archive.with_name(f".{archive.name}.saving")
    try:
        with zipfile.ZipFile(archive) as reader:
            names = reader.namelist()
            if reader.read(source.member) != source.patch.data:
                raise PatchError(
                    f"{source.member} changed in {archive.name} since it was opened. Nothing was saved."
                )
            _keep_copy(reader.read(source.member), PurePosixPath(source.member).name, keep)
            prefix = source.member.rpartition("/")[0]
            prefix = f"{prefix}/" if prefix else ""
            replace = {source.member: data}
            for path, content in edits.items():
                for member in _changed_file_members(names, prefix, path):
                    replace[member] = content
            with zipfile.ZipFile(temporary, "w") as writer:
                writer.comment = reader.comment
                for info in reader.infolist():
                    payload = replace.get(info.filename)
                    if payload is None:
                        payload = reader.read(info)
                    writer.writestr(info, payload, compress_type=info.compress_type)
        os.replace(temporary, archive)
    except (OSError, zipfile.BadZipFile) as exc:
        temporary.unlink(missing_ok=True)
        raise PatchError(f"{archive.name} could not be updated: {exc}") from exc
    except PatchError:
        temporary.unlink(missing_ok=True)
        raise
    return archive
