"""Review actual working files, apply only the reviewed transformation, then commit it on request."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
import time
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextvars import copy_context
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path

from . import cancel
from .git import Git
from .patch import Patch, PatchError, replace_block, safe_path
from .storage import path_key, repository_lock

MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_TOTAL_BYTES = 256 * 1024 * 1024
MAX_INDEX_OUTPUT = 64 * 1024 * 1024
LOCK_WAIT = 3.0
AGAINST_HEAD = ("diff", "--name-only", "-z", "--no-renames", "HEAD")


def together(*questions) -> list:
    """Ask Git independent things at the same time, because starting a program is slow on
    Windows. Only for reads. The first problem in the given order is raised."""
    with ThreadPoolExecutor(max_workers=len(questions), thread_name_prefix="git") as pool:
        answers = [pool.submit(copy_context().run, question) for question in questions]
        return [answer.result() for answer in answers]


@dataclass(frozen=True)
class FileState:
    path: str
    content: bytes | None
    mode: int = 0

    @property
    def digest(self) -> str | None:
        return hashlib.sha256(self.content).hexdigest() if self.content is not None else None


@dataclass(frozen=True)
class RepoState:
    root: Path
    git_dir: Path
    head: bytes
    branch: bytes
    index_digest: str
    config_digest: str
    filter_drivers: tuple[str, ...]
    attributes_file: Path | None
    index_boundaries: frozenset[str]

    @property
    def branch_label(self) -> str:
        return self.branch.decode("utf-8", "replace").strip() or "Detached HEAD"


@dataclass(frozen=True)
class Candidate:
    root: Path
    status: str
    reason: str
    score: int
    branch: str = ""


@dataclass(frozen=True)
class Review:
    patch: Patch
    repo: RepoState
    before: tuple[FileState, ...]
    after: tuple[FileState, ...]
    diagnostics: str
    attribute_digest: str
    dirty: tuple[str, ...] = ()

    def pair(self, index: int) -> tuple[FileState, FileState]:
        change = self.patch.files[index]
        before = next((s for s in self.before if s.path == change.old), FileState("", None))
        after = next((s for s in self.after if s.path == change.new), FileState("", None))
        return before, after


@dataclass(frozen=True)
class Applied:
    backup: Path
    diagnostics: str
    verified: bool
    review: Review | None = None


class ApplyError(PatchError):
    def __init__(self, message: str, backup: Path | None = None):
        super().__init__(message)
        self.backup = backup


class Outdated(ApplyError):
    """Files changed in a way the user has not seen. Nothing was applied."""


class CommitError(PatchError):
    pass


def still_reviewed(old: Review, new: Review, known: dict[str, tuple[str, int]] | None = None):
    """Whether a review also covers a newer check of the same patch.

    Every file has to be as it was, or as an earlier patch from this window left it.
    `known` maps those paths to their digest and mode. Commits, a refreshed index and
    unrelated files do not matter."""
    known = known or {}
    same_place = (
        old.patch.data == new.patch.data
        and old.repo.root == new.repo.root
        and old.repo.git_dir == new.repo.git_dir
        and old.repo.branch == new.repo.branch
        and old.attribute_digest == new.attribute_digest
    )
    if not same_place or len(old.before) != len(new.before):
        return False
    states = zip(old.before, new.before, old.after, new.after, strict=True)
    for was, now, result, new_result in states:
        if was == now:
            if result != new_result:
                return False
        elif known.get(now.path) != (now.digest, now.mode):
            return False
    return True


class AlreadyApplied(PatchError):
    """The working files already contain the patch."""


@dataclass(frozen=True)
class CommitPlan:
    """What a commit of a review's files would contain right now."""

    root: Path
    branch: str
    upstream: str
    paths: tuple[str, ...]
    untracked: tuple[str, ...]
    ignored: tuple[str, ...]
    dirty: tuple[str, ...]
    edited: tuple[str, ...]
    problem: str = ""

    @property
    def empty(self) -> bool:
        return not self.problem and not self.paths

    @property
    def warnings(self) -> tuple[str, ...]:
        notes = []
        if self.dirty:
            notes.append(
                "Already changed before the patch, so the commit includes those edits too: "
                + ", ".join(self.dirty[:6])
                + (" …" if len(self.dirty) > 6 else "")
            )
        if self.edited:
            notes.append(
                "Changed after Apply, committed as they are now: "
                + ", ".join(self.edited[:6])
                + (" …" if len(self.edited) > 6 else "")
            )
        if self.ignored:
            notes.append(
                "Matched by .gitignore and left out of the commit: "
                + ", ".join(self.ignored[:6])
                + (" …" if len(self.ignored) > 6 else "")
            )
        return tuple(notes)

    def same_content(self, other: CommitPlan) -> bool:
        return (
            self.root,
            self.branch,
            self.paths,
            self.untracked,
            self.ignored,
            self.dirty,
            self.edited,
            self.problem,
        ) == (
            other.root,
            other.branch,
            other.paths,
            other.untracked,
            other.ignored,
            other.dirty,
            other.edited,
            other.problem,
        )


@dataclass(frozen=True)
class Committed:
    oid: str
    short: str
    branch: str
    subject: str
    clean: bool
    output: str


@dataclass(frozen=True)
class Progress:
    """How far an applied patch got, whichever program did it.

    `commit` is the last commit once it contains the patch, `left` counts files that are
    still uncommitted after a commit took only some of them."""

    commit: Committed | None
    upstream: str
    ahead: int
    left: int = 0


@dataclass(frozen=True)
class Pushed:
    branch: str
    upstream: str
    output: str


def commit_message(text: str) -> str:
    """Normalize line endings and outer blank lines; refuse a message without a subject."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    while lines and not lines[-1].strip():
        lines.pop()
    if not lines:
        raise CommitError("Write a commit message first.")
    return "\n".join(line.rstrip() for line in lines) + "\n"


def _chunks(paths, limit: int = 6000):
    chunk, size = [], 0
    for path in paths:
        if chunk and size + len(path) > limit:
            yield chunk
            chunk, size = [], 0
        chunk.append(path)
        size += len(path) + 3
    if chunk:
        yield chunk


def _nul_paths(paths) -> bytes:
    return b"".join(p.encode("utf-8") + b"\0" for p in paths)


REPARSE_POINT = 0x400
NAME_SURROGATE = 0x20000000


def is_link(info: os.stat_result) -> bool:
    """Symlinks and junctions redirect paths; OneDrive and dedup reparse points do not."""
    if stat.S_ISLNK(info.st_mode):
        return True
    if not getattr(info, "st_file_attributes", 0) & REPARSE_POINT:
        return False
    tag = getattr(info, "st_reparse_tag", 0)
    return not tag or bool(tag & NAME_SURROGATE)


def _safe_target(root: Path, relative: str) -> Path:
    target = root.joinpath(*relative.split("/"))
    current = root
    parts = relative.split("/")
    for i, part in enumerate(parts):
        current = current / part
        try:
            st = current.lstat()
        except FileNotFoundError:
            continue
        if is_link(st):
            raise PatchError(f"Symlink or junction in affected path: {relative}")
        last = i == len(parts) - 1
        if last:
            if not stat.S_ISREG(st.st_mode):
                raise PatchError(f"Affected path is not a regular file: {relative}")
            if st.st_nlink > 1:
                raise PatchError(f"Hard-linked files require manual handling: {relative}")
        else:
            if not stat.S_ISDIR(st.st_mode):
                raise PatchError(f"Parent is not a directory: {relative}")
            if (current / ".git").exists():
                raise PatchError(f"Patch crosses a nested repository: {relative}")
    if not target.resolve().is_relative_to(root):
        raise PatchError(f"Path escapes the repository: {relative}")
    return target


def _wait_for_lock(lock: Path) -> bool:
    """Editors and other Git clients hold the index lock for a moment, for example to refresh it.
    Tells whether there was something to wait for."""
    deadline = time.monotonic() + LOCK_WAIT
    waited = False
    while lock.exists():
        waited = True
        cancel.check()
        if time.monotonic() > deadline:
            raise PatchError(
                "Another program is using this repository (index.lock). "
                "Wait until it is done, then click Check."
            )
        time.sleep(0.05)
    return waited


def _missing_file(root: Path, patch: Patch) -> str:
    """A changed file that is absent under both names, so the patch cannot fit or be applied.

    Answers for a repository's top folder without starting Git."""
    if not (root / ".git").exists():
        return ""
    for change in patch.files:
        if change.old and change.new:
            if not any((root / name).exists() for name in (change.old, change.new)):
                return change.old
    return ""


def history_mark(git_dir: Path, branch: str, upstream: str) -> tuple:
    """Changes when someone commits, pushes, fetches or switches branches. Starts no Git."""
    common = git_dir
    try:
        common = git_dir / (git_dir / "commondir").read_text(encoding="utf-8").strip()
    except OSError:
        pass
    places = [
        git_dir / "HEAD",
        git_dir / "logs" / "HEAD",
        common / "refs" / "heads" / branch,
        common / "packed-refs",
    ]
    if upstream:
        places.append(common / "refs" / "remotes" / upstream)
    mark = []
    for place in places:
        try:
            info = place.stat()
            mark.append((info.st_mtime_ns, info.st_size))
        except OSError:
            mark.append(None)
    return tuple(mark)


MAX_PREVIEW_IMAGE = 8 * 1024 * 1024


def repository_image(root: Path, relative: str) -> bytes | None:
    """A picture shown in formatted Markdown, read only from inside the repository."""
    try:
        target = _safe_target(root, safe_path(relative))
        if target.stat().st_size > MAX_PREVIEW_IMAGE:
            return None
        return target.read_bytes()
    except (OSError, PatchError, ValueError):
        return None


def _read_signature(info: os.stat_result) -> tuple[int, ...]:
    return (
        info.st_dev,
        info.st_ino,
        info.st_size,
        info.st_mtime_ns,
        info.st_ctime_ns,
        info.st_mode,
        info.st_nlink,
    )


def snapshot(root: Path, paths: tuple[str, ...]) -> tuple[FileState, ...]:
    result = []
    total = 0
    for relative in paths:
        cancel.check()
        target = _safe_target(root, relative)
        try:
            before = target.stat()
        except FileNotFoundError:
            result.append(FileState(relative, None))
            continue
        if before.st_size > MAX_FILE_BYTES:
            raise PatchError(f"Affected file exceeds 32 MiB: {relative}")
        with target.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            content = stream.read(MAX_FILE_BYTES + 1)
            after = os.fstat(stream.fileno())
            # Windows path stat and descriptor fstat can report different ctime values
            # compare each API with itself, and also verify the pathname still exists safely
            try:
                current = _safe_target(root, relative).stat()
            except FileNotFoundError as error:
                raise PatchError(
                    f"File disappeared while being read: {relative}. Run Check again."
                ) from error
        total += len(content)
        if len(content) > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
            raise PatchError("Affected file data exceeds the 32 MiB/file or 256 MiB/review limit.")
        if (
            _read_signature(before) != _read_signature(current)
            or _read_signature(opened) != _read_signature(after)
            or len(content) != after.st_size
            or len(content) != current.st_size
        ):
            raise PatchError(f"File changed while being read: {relative}. Run Check again.")
        result.append(FileState(relative, content, stat.S_IMODE(current.st_mode)))
    return tuple(result)


def _line_endings(lines: list[bytes]) -> str:
    crlf = sum(line.endswith(b"\r") for line in lines)
    if not lines or crlf not in (0, len(lines)):
        return "mixed" if lines else ""
    return "CRLF" if crlf else "LF"


def eol_hint(patch: Patch, before: tuple[FileState, ...]) -> str:
    """Point out the most common cause of a conflict: different line endings."""
    files = {state.path: state.content for state in before if state.content}
    for change in patch.files:
        content = files.get(change.old or "")
        if not content or change.binary:
            continue
        old_lines = [
            line[1:]
            for line in change.raw.split(b"\n")
            if line[:1] in (b" ", b"-") and not line.startswith(b"--- ")
        ]
        patch_style = _line_endings(old_lines)
        lines = content.split(b"\n")
        file_style = _line_endings(lines[:-1] if content.endswith(b"\n") else lines)
        styles = {patch_style, file_style}
        if len(styles) == 2 and "" not in styles and "mixed" not in styles:
            return (
                f"Possible cause: the patch uses {patch_style} line endings but {change.old} "
                f"uses {file_style}. Ask for a patch made from the {file_style} file."
            )
    return ""


def attribute_paths(paths: tuple[str, ...]) -> tuple[str, ...]:
    result = {".gitattributes"}
    for path in paths:
        parts = path.split("/")
        result.update("/".join((*parts[:i], ".gitattributes")) for i in range(1, len(parts)))
    return tuple(sorted(result))


def validate_boundaries(repo: RepoState, paths: tuple[str, ...]) -> None:
    for path in paths:
        parts = path.casefold().split("/")
        for size in range(1, len(parts) + 1):
            prefix = "/".join(parts[:size])
            if prefix in repo.index_boundaries:
                raise PatchError(
                    f"Affected path crosses an indexed submodule or symlink boundary: {path}"
                )


class Engine:
    def __init__(self, git: Git, data_dir: Path):
        self.git = git
        self.data_dir = data_dir

    def repo_state(self, folder: Path) -> RepoState:
        def questions(place: Path) -> list:
            return [
                lambda: self.git.run(
                    place, "ls-files", "--stage", "-z", max_output=MAX_INDEX_OUTPUT
                ),
                lambda: self.git.run(place, "config", "--null", "--list"),
                lambda: self.git.run(place, "rev-parse", "--verify", "--quiet", "HEAD"),
                lambda: self.git.run(place, "symbolic-ref", "--quiet", "--short", "HEAD"),
            ]

        places, *answers = together(
            lambda: self.git.run(folder, "rev-parse", "--show-toplevel", "--absolute-git-dir"),
            *questions(folder),
        )
        lines = places.require().stdout.splitlines()
        if len(lines) != 2:
            raise PatchError("Git returned an unexpected repository location.")
        root, git_dir = (Path(os.fsdecode(line)).resolve(strict=True) for line in lines)
        if _wait_for_lock(git_dir / "index.lock") or root != Path(folder).resolve():
            # another program was writing, or this is a folder inside the repository
            answers = together(*questions(root))
        listing, config, head_result, branch = answers
        entries = listing.require().stdout
        boundaries = set()
        for entry in entries.split(b"\0"):
            if not entry:
                continue
            metadata, separator, path = entry.partition(b"\t")
            fields = metadata.split()
            if not separator or len(fields) != 3:
                raise PatchError("Git returned an invalid index inventory.")
            mode, _, stage = fields
            if stage != b"0":
                raise PatchError("This repository has unresolved index conflicts.")
            if mode not in (b"100644", b"100755"):
                boundaries.add(path.decode("utf-8", "surrogateescape").casefold())
        for name in (
            "MERGE_HEAD",
            "CHERRY_PICK_HEAD",
            "REVERT_HEAD",
            "rebase-merge",
            "rebase-apply",
        ):
            if (git_dir / name).exists():
                raise PatchError(f"Finish the active Git operation first ({name}).")
        config = config.require().stdout
        keys = {entry.split(b"\n", 1)[0].decode("utf-8") for entry in config.split(b"\0")}
        if "core.sparsecheckout" in keys:
            sparse = self.git.run(root, "config", "--bool", "core.sparseCheckout").require()
            if sparse.stdout.strip() == b"true":
                raise PatchError("Sparse checkouts are unsupported. Use a full working tree.")
        if head_result.code not in (0, 1):
            head_result.require()
        if branch.code not in (0, 1):
            branch.require()
        attributes_file = None
        if "core.attributesfile" in keys:
            attr_config = self.git.run(root, "config", "--path", "--get", "core.attributesFile")
            attr_path = attr_config.require().stdout.rstrip(b"\r\n")
            attributes_file = (root / os.fsdecode(attr_path)).resolve() if attr_path else None
        drivers = set()
        for key in keys:
            if key.startswith("filter.") and key.rsplit(".", 1)[-1] in (
                "clean",
                "smudge",
                "process",
                "required",
            ):
                drivers.add(key[len("filter.") :].rsplit(".", 1)[0])
        return RepoState(
            root,
            git_dir,
            head_result.stdout,
            branch.stdout,
            hashlib.sha256(entries).hexdigest(),
            hashlib.sha256(config).hexdigest(),
            tuple(sorted(drivers)),
            attributes_file,
            frozenset(boundaries),
        )

    def attributes(
        self,
        root: Path,
        patch: Patch,
        git_dir: Path | None = None,
        attributes_file: Path | None = None,
        filters: tuple[str, ...] = (),
    ) -> str:
        route = (f"--git-dir={git_dir}", f"--work-tree={root}") if git_dir else ()
        if attributes_file is not None:
            route += ("-c", f"core.attributesFile={attributes_file}")
        data = b"".join(p.encode("utf-8") + b"\0" for p in patch.paths)
        raw = (
            self.git.run(root, *route, "check-attr", "--all", "-z", "--stdin", data=data)
            .require()
            .stdout
        )
        fields = raw.split(b"\0")[:-1]
        if len(fields) % 3:
            raise PatchError("Git returned an invalid attribute inventory.")
        rows = sorted(tuple(fields[i : i + 3]) for i in range(0, len(fields), 3))
        for path, name, value in rows:
            if name == b"filter" and (
                value not in (b"unspecified", b"unset")
                or value.decode("utf-8", "replace") in filters
            ):
                raise PatchError(
                    "External Git filters require manual handling (including Git LFS): "
                    + path.decode("utf-8", "replace")
                )
        return hashlib.sha256(b"\0".join(part for row in rows for part in row)).hexdigest()

    def validate_inventory(self, patch: Patch, root: Path) -> None:
        result = self.git.apply(root, patch.data, "--numstat", "-z").require()
        entries = [r for r in result.stdout.split(b"\0") if r]
        if len(entries) != len(patch.files):
            raise PatchError("Git and the review parser disagree about the file inventory.")
        for item, change in zip(entries, patch.files, strict=True):
            pieces = item.split(b"\t", 2)
            if len(pieces) != 3:
                raise PatchError("Unsupported Git patch inventory.")
            add, remove, path = pieces
            if path.decode("utf-8", "strict") != change.path:
                raise PatchError("Git and the review parser disagree about a filename.")
            if change.binary:
                valid = add == remove == b"-"
            else:
                valid = add == str(change.added).encode() and remove == str(change.removed).encode()
            if not valid:
                raise PatchError(
                    "Git and the review parser disagree about the changes. Export a single cumulative Git diff."
                )

    def checks(self, root: Path, patch: Patch, filters: tuple[str, ...] = ()) -> tuple[str, str]:
        forward, reverse = together(
            lambda: self.git.apply(root, patch.data, "--check", filters=filters),
            lambda: self.git.apply(root, patch.data, "--reverse", "--check", filters=filters),
        )
        for result in (forward, reverse):
            if result.code not in (0, 1):
                result.require()
        if forward.code == 0 and reverse.code == 1:
            return "ready", forward.detail
        if forward.code == 0 and reverse.code == 0:
            return (
                "ambiguous",
                "Patch applies in both directions. Context is ambiguous; manual Git review is required.",
            )
        if reverse.code == 0:
            return "applied", "Patch appears already applied (reverse check succeeds)."
        return "conflict", forward.detail or "The patch does not apply to these files."

    def _verdict(self, repo: RepoState, patch: Patch) -> tuple[str, str, str]:
        """The attributes of the files, and whether the patch fits."""
        _, attributes, (status, diagnostics) = together(
            lambda: self.validate_inventory(patch, repo.root),
            lambda: self.attributes(repo.root, patch, filters=repo.filter_drivers),
            lambda: self.checks(repo.root, patch, repo.filter_drivers),
        )
        return attributes, status, diagnostics

    def probe(self, folder: Path, patch: Patch) -> Candidate:
        try:
            missing = _missing_file(folder, patch)
            if missing:
                score = sum((folder / p).exists() for p in patch.paths)
                return Candidate(folder, "conflict", f"{missing} does not exist here.", score)
            repo = self.repo_state(folder)
            validate_boundaries(repo, patch.paths)
            score = 0
            for p in patch.paths:
                if _safe_target(repo.root, p).exists():
                    score += 1
            _, status, reason = self._verdict(repo, patch)
            return Candidate(repo.root, status, reason, score, repo.branch_label)
        except (PatchError, OSError, UnicodeError) as exc:
            return Candidate(folder, "blocked", str(exc), -1)

    def detect(self, folders: list[str], patch: Patch) -> tuple[Candidate, ...]:
        unique = list({path_key(f): f for f in reversed(folders)}.values())[::-1][:50]
        result = []
        with ThreadPoolExecutor(max_workers=4, thread_name_prefix="repo-check") as pool:
            jobs = [pool.submit(copy_context().run, self.probe, Path(f), patch) for f in unique]
            for future in as_completed(jobs):
                result.append(future.result())
        return tuple(sorted(result, key=lambda c: (c.status != "ready", -c.score, str(c.root))))

    def review(self, folder: Path, patch: Patch) -> Review:
        repo = self.repo_state(folder)
        validate_boundaries(repo, patch.paths)
        paths = patch.paths
        touched = set(paths)
        before = snapshot(repo.root, paths)
        support_paths = tuple(p for p in attribute_paths(paths) if p not in touched)
        validate_boundaries(repo, support_paths)
        support = snapshot(repo.root, support_paths)
        attributes, status, diagnostics = self._verdict(repo, patch)
        if status == "applied":
            raise AlreadyApplied(diagnostics)
        if status != "ready":
            hint = eol_hint(patch, before) if status == "conflict" else ""
            raise PatchError(diagnostics + (f"\n{hint}" if hint else ""))
        with tempfile.TemporaryDirectory(
            prefix="patch2repo-preview-", ignore_cleanup_errors=True
        ) as directory:
            sandbox = Path(directory).resolve()
            for file in (*before, *support):
                if file.content is not None:
                    target = sandbox / file.path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(file.content)
                    target.chmod(file.mode)
            # use the original read-only Git context with an explicitly isolated work tree
            # this preserves Git's attributes, encoding, ident and EOL semantics
            trial = self.git.apply(
                sandbox,
                patch.data,
                sandbox=True,
                git_dir=repo.git_dir,
                filters=repo.filter_drivers,
                attributes_file=repo.attributes_file,
            )
            if trial.code:
                raise PatchError(
                    "Could not build an isolated preview. No repository files changed.\n"
                    + trial.detail
                )
            self.attributes(sandbox, patch, repo.git_dir, repo.attributes_file, repo.filter_drivers)
            after = snapshot(sandbox, patch.paths)
        state, rules, dirty = together(
            lambda: self.repo_state(repo.root),
            lambda: self.attributes(repo.root, patch, filters=repo.filter_drivers),
            lambda: self.local_changes(repo, before),
        )
        if (
            state != repo
            or rules != attributes
            or snapshot(repo.root, patch.paths) != before
            or snapshot(repo.root, support_paths) != support
        ):
            raise PatchError("Repository changed during preview. Run Check again.")
        if before == after:
            raise PatchError("The patch produces no working-file changes.")
        return Review(patch, repo, before, after, diagnostics, attributes, dirty)

    def pick_up(self, folder: Path, patch: Patch) -> tuple[Review, CommitPlan, bool]:
        """The review of a patch that is already in the working files, to commit it later.

        Also tells whether the last commit already contains the patch. The state before
        the patch is rebuilt in a temporary folder, and the repository is never written."""
        repo = self.repo_state(folder)
        validate_boundaries(repo, patch.paths)
        paths = patch.paths
        after = snapshot(repo.root, paths)
        support_paths = tuple(p for p in attribute_paths(paths) if p not in set(paths))
        validate_boundaries(repo, support_paths)
        support = snapshot(repo.root, support_paths)
        attributes, status, diagnostics = self._verdict(repo, patch)
        if status != "applied":
            raise PatchError("The patch is not applied in this repository.")
        with tempfile.TemporaryDirectory(
            prefix="patch2repo-pick-up-", ignore_cleanup_errors=True
        ) as directory:
            sandbox = Path(directory).resolve()
            for file in (*after, *support):
                if file.content is not None:
                    target = sandbox / file.path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(file.content)
                    target.chmod(file.mode)
            self.git.apply(
                sandbox,
                patch.data,
                "--reverse",
                sandbox=True,
                git_dir=repo.git_dir,
                filters=repo.filter_drivers,
                attributes_file=repo.attributes_file,
            ).require()
            before = snapshot(sandbox, paths)
            dirty = self._differs_from_head(repo, sandbox, before)
        if self.repo_state(repo.root) != repo or snapshot(repo.root, paths) != after:
            raise PatchError("Repository changed during the check. Run Check again.")
        review = Review(patch, repo, before, after, diagnostics, attributes, dirty)
        return review, self.commit_plan(review), self._in_last_commit(repo, patch)

    def _in_last_commit(self, repo: RepoState, patch: Patch) -> bool:
        return bool(repo.head) and self._contains(repo.root, patch, "HEAD")

    def _contains(self, root: Path, patch: Patch, commit: str) -> bool:
        """Whether a commit already has the result of a patch."""
        with tempfile.TemporaryDirectory(
            prefix="patch2repo-index-", ignore_cleanup_errors=True
        ) as directory:
            env = {"GIT_INDEX_FILE": str(Path(directory) / "index")}
            self.git.run(root, "read-tree", commit, extra_env=env).require()
            check = ("apply", "--cached", "--check", "--reverse", "-p1", "-")
            return self.git.run(root, *check, data=patch.data, extra_env=env).code == 0

    def find_commit(self, root: Path, patch: Patch, since: float) -> Committed | None:
        """The first commit after a point in time that contains a patch."""
        entries = self.git.run(
            root,
            "--literal-pathspecs",
            "log",
            "--reverse",
            "--max-count=200",
            "--format=%H%x00%h%x00%ct%x00%s%x00%D%x1e",
            f"--since={int(since) - 5}",
            "HEAD",
            "--",
            *patch.paths[:60],
        )
        if entries.code:
            return None
        for entry in entries.stdout.decode("utf-8", "replace").split("\x1e")[:12]:
            fields = entry.strip("\n").split("\0")
            if len(fields) < 5:
                continue
            cancel.check()
            if self._contains(root, patch, fields[0]):
                return Committed(fields[0], fields[1], "", fields[3], True, "")
        return None

    def _differs_from_head(self, repo: RepoState, sandbox: Path, states) -> tuple[str, ...]:
        """Paths that had other uncommitted edits when the patch was applied."""
        committed: dict[str, str] = {}
        if repo.head:
            for chunk in _chunks([state.path for state in states]):
                listing = self.git.run(
                    repo.root, "--literal-pathspecs", "ls-tree", "-z", "HEAD", "--", *chunk
                ).require()
                for entry in listing.stdout.split(b"\0"):
                    if entry:
                        info, path = entry.split(b"\t", 1)
                        oid = info.split()[2].decode()
                        committed[path.decode("utf-8", "surrogateescape")] = oid
        found = []
        for state in states:
            oid = ""
            if state.content is not None:
                route = (f"--git-dir={repo.git_dir}", f"--work-tree={sandbox}")
                if repo.attributes_file is not None:
                    route += ("-c", f"core.attributesFile={repo.attributes_file}")
                result = self.git.run(
                    sandbox,
                    *route,
                    "-c",
                    "core.safecrlf=false",
                    "hash-object",
                    f"--path={state.path}",
                    "--stdin",
                    data=state.content,
                ).require()
                oid = result.stdout.decode().strip()
            if oid != committed.get(state.path, ""):
                found.append(state.path)
        return tuple(found)

    def rebuild(self, review: Review, index: int, content: bytes) -> Patch:
        """Return the patch with one file's section regenerated so it produces content."""
        return self.rebuild_files(review, {index: content})

    def rebuild_files(self, review: Review, contents: dict[int, bytes]) -> Patch:
        """Return the patch with the sections of some files regenerated from new contents.

        Git hashes both sides with the repository's own attributes and configuration,
        into a throwaway object store, so the repository itself is never written. A file
        that no longer differs from the working folder leaves the patch."""
        from .edits import edit_blocker, modes

        patch, repo = review.patch, review.repo
        edits = {}
        for index, content in contents.items():
            change = patch.files[index]
            blocker = edit_blocker(change)
            if blocker:
                raise PatchError(blocker)
            before = next(state for state in review.before if state.path == change.path)
            edits[index] = (change.path, before.content, content, *modes(change))
        paths = tuple(path for path, *_ in edits.values())
        support_paths = tuple(p for p in attribute_paths(paths) if p not in paths)
        validate_boundaries(repo, support_paths)
        with tempfile.TemporaryDirectory(prefix="patch2repo-edit-") as directory:
            folder = Path(directory).resolve()
            sandbox = folder / "tree"
            sandbox.mkdir()
            for state in snapshot(repo.root, support_paths):
                if state.content is not None:
                    target = sandbox / state.path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(state.content)
            env = {
                "GIT_OBJECT_DIRECTORY": str(folder / "objects"),
                "GIT_INDEX_FILE": str(folder / "index"),
            }
            route = [f"--git-dir={repo.git_dir}", f"--work-tree={sandbox}"]
            route += ["-c", "core.safecrlf=false", "--literal-pathspecs"]
            if repo.attributes_file is not None:
                route += ["-c", f"core.attributesFile={repo.attributes_file}"]
            for name in repo.filter_drivers:
                route += ["-c", f"filter.{name}.clean=", "-c", f"filter.{name}.required=false"]
            (folder / "objects").mkdir()

            def git(*args, data=None):
                return self.git.run(sandbox, *route, *args, data=data, extra_env=env).require()

            def tree(side: int) -> str:
                git("read-tree", "--empty")
                rows = []
                for edit in edits.values():
                    path, data, mode = edit[0], edit[1 + side], edit[3 + side]
                    if data is not None:
                        oid = git("hash-object", "-w", f"--path={path}", "--stdin", data=data)
                        blob = oid.stdout.decode().strip()
                        rows.append(f"{mode} {blob}\t{path}\0".encode())
                if rows:
                    git("update-index", "-z", "--index-info", data=b"".join(rows))
                return git("write-tree").stdout.decode().strip()

            first, second = tree(0), tree(1)
            blocks = git(
                "diff",
                "--binary",
                "--full-index",
                "--no-color",
                "--no-ext-diff",
                "--no-textconv",
                "--no-renames",
                "--src-prefix=a/",
                "--dst-prefix=b/",
                first,
                second,
            ).stdout
        rebuilt = {}
        if blocks:
            for change in Patch.parse(blocks, patch.name).files:
                rebuilt[change.path] = change.raw
        # from the last file to the first, because a file may leave the patch
        for index in sorted(edits, reverse=True):
            data = replace_block(patch, index, rebuilt.get(edits[index][0], b""))
            if not re.search(rb"(?m)^diff --git ", data):
                raise PatchError("After this edit the patch would change nothing.")
            patch = replace(patch, data=data)
        return Patch.parse(patch.data, patch.name)

    def _listed(self, root: Path, args: tuple[str, ...], paths) -> set[str]:
        found = set()
        for chunk in _chunks(paths):
            result = self.git.run(root, "--literal-pathspecs", *args, "--", *chunk).require()
            found.update(
                p.decode("utf-8", "surrogateescape") for p in result.stdout.split(b"\0") if p
            )
        return found

    def local_changes(self, repo: RepoState, before: tuple[FileState, ...]) -> tuple[str, ...]:
        """Paths whose working copy already differed from HEAD before the patch."""
        paths = [state.path for state in before]
        existing = [state.path for state in before if state.content is not None]
        tracked, different = together(
            lambda: self._listed(repo.root, ("ls-files", "-z"), paths),
            lambda: self._listed(repo.root, AGAINST_HEAD, paths) if repo.head else set(existing),
        )
        changed = (set(existing) - tracked) | different
        return tuple(p for p in paths if p in changed)

    def commit_plan(self, review: Review) -> CommitPlan:
        root, paths = review.repo.root, review.patch.paths
        repo, identity, upstream, tracked, differing = together(
            lambda: self.repo_state(root),
            lambda: self.git.run(root, "var", "GIT_COMMITTER_IDENT"),
            lambda: self.git.run(
                root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"
            ),
            lambda: self._listed(root, ("ls-files", "-z"), paths),
            # before the first commit there is nothing to compare with
            lambda: self._listed(root, AGAINST_HEAD, paths) if review.repo.head else set(paths),
        )
        if repo.head and not review.repo.head:
            differing = self._listed(root, AGAINST_HEAD, paths)
        branch = repo.branch.decode("utf-8", "replace").strip()
        problem = ""
        if not branch:
            problem = "HEAD is detached. Check out a branch before committing."
        if identity.code and not problem:
            problem = (
                "Git does not know your name and email yet. Set them once with "
                'git config --global user.name "Your Name" and '
                "git config --global user.email you@example.com."
            )
        present = {p for p in paths if _safe_target(root, p).exists()}
        untracked = [p for p in paths if p in present and p not in tracked]
        ignored: set[str] = set()
        if untracked:
            check = self.git.run(
                root,
                "check-ignore",
                "-z",
                "--no-index",
                "--stdin",
                data=_nul_paths(untracked),
            )
            if check.code not in (0, 1):
                check.require()
            ignored = {p.decode("utf-8", "surrogateescape") for p in check.stdout.split(b"\0") if p}
        candidates = [p for p in paths if (p in tracked or p in present) and p not in ignored]
        commit_paths = tuple(
            p for p in candidates if p in differing or (p in present and p not in tracked)
        )
        current = dict(zip(paths, snapshot(root, paths), strict=True))
        expected = {state.path: state for state in review.after}
        edited = tuple(
            p for p in paths if p in expected and current[p].content != expected[p].content
        )
        return CommitPlan(
            root,
            branch,
            upstream.stdout.decode("utf-8", "replace").strip() if upstream.code == 0 else "",
            commit_paths,
            tuple(p for p in untracked if p not in ignored),
            tuple(sorted(ignored)),
            tuple(p for p in review.dirty if p in commit_paths),
            tuple(p for p in edited if p in commit_paths),
            problem,
        )

    def _run_unlocked(self, root: Path, *args, **options):
        """Run a command again while another program holds the index lock.

        Git takes the lock before it changes anything, so nothing runs twice."""
        deadline = time.monotonic() + LOCK_WAIT
        while True:
            result = self.git.run(root, *args, **options)
            locked = result.code and re.search(r"index\.lock'?: File exists", result.detail)
            if not locked or time.monotonic() > deadline:
                return result
            time.sleep(0.1)

    def commit(self, review: Review, message: str, accepted: CommitPlan) -> Committed:
        """Commit only the review's files, as accepted by the user, with git commit."""
        text = commit_message(message)
        with repository_lock(self.data_dir, review.repo.root):
            plan = self.commit_plan(review)
            if plan.problem:
                raise CommitError(plan.problem)
            if not plan.same_content(accepted):
                raise CommitError(
                    "The files changed while the commit was being prepared. Nothing was committed. Try again."
                )
            if plan.empty:
                raise CommitError("Nothing to commit. These files already match the last commit.")
            root = plan.root
            added = plan.untracked
            if added:
                self._run_unlocked(
                    root,
                    "--literal-pathspecs",
                    "add",
                    "--intent-to-add",
                    "--pathspec-from-file=-",
                    "--pathspec-file-nul",
                    data=_nul_paths(added),
                ).require()
            with tempfile.TemporaryDirectory(prefix="patch2repo-commit-") as folder:
                message_file = Path(folder) / "message.txt"
                message_file.write_bytes(text.encode("utf-8"))
                result = self._run_unlocked(
                    root,
                    "--literal-pathspecs",
                    "-c",
                    "i18n.commitEncoding=UTF-8",
                    "commit",
                    f"--file={message_file}",
                    "--cleanup=whitespace",
                    "--pathspec-from-file=-",
                    "--pathspec-file-nul",
                    data=_nul_paths(plan.paths),
                    timeout=300,
                )
            if result.code:
                if added:
                    self.git.run(
                        root,
                        "--literal-pathspecs",
                        "rm",
                        "--cached",
                        "--quiet",
                        "--ignore-unmatch",
                        "--pathspec-from-file=-",
                        "--pathspec-file-nul",
                        data=_nul_paths(added),
                    )
                raise CommitError(
                    "Git did not create the commit. Nothing was committed.\n" + result.detail
                )
            oid, short, remaining = together(
                lambda: self.git.run(root, "rev-parse", "HEAD").require(),
                lambda: self.git.run(root, "rev-parse", "--short", "HEAD").require(),
                lambda: self._listed(root, AGAINST_HEAD, plan.paths),
            )
            return Committed(
                oid.stdout.decode().strip(),
                short.stdout.decode().strip(),
                plan.branch,
                text.split("\n", 1)[0],
                not remaining,
                result.detail,
            )

    def is_pushed(self, root: Path, commit: str) -> bool:
        """Whether a branch of a server is known to hold a commit."""
        listing = ("for-each-ref", "--count=1", f"--contains={commit}", "refs/remotes")
        result = self.git.run(root, *listing)
        return not result.code and bool(result.stdout.strip())

    def unpushed(self, root: Path, branch: str) -> tuple[str, int]:
        """The upstream of a branch and how many commits it is missing."""
        server = f"{branch}@{{upstream}}"
        name, count = together(
            lambda: self.git.run(root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", server),
            lambda: self.git.run(root, "rev-list", "--count", f"{server}..{branch}", "--"),
        )
        if name.code:
            return "", 0
        ahead = int(count.stdout) if count.code == 0 else 0
        return name.stdout.decode("utf-8", "replace").strip(), ahead

    def last_commit(self, root: Path, branch: str) -> Committed:
        fields = self.git.run(root, "log", "-1", "--format=%H%x00%h%x00%s", "HEAD").require()
        oid, short, subject = fields.stdout.decode("utf-8", "replace").strip().split("\0", 2)
        return Committed(oid, short, branch, subject, True, "")

    def progress(self, review: Review, committed: bool) -> Progress:
        """Look whether an applied patch was committed or pushed, here or in another program."""
        root = review.repo.root
        branch = review.repo.branch.decode("utf-8", "replace").strip()
        if committed:
            return Progress(None, *self.unpushed(root, branch))
        head = self.git.run(root, "rev-parse", "--verify", "--quiet", "HEAD").stdout
        current = self.git.run(root, "symbolic-ref", "--quiet", "--short", "HEAD").stdout
        if not head or head == review.repo.head or current != review.repo.branch:
            return Progress(None, *self.unpushed(root, branch))
        touched = True
        if review.repo.head:
            old = review.repo.head.decode().strip()
            touched = bool(
                self._listed(
                    root,
                    ("diff", "--name-only", "-z", "--no-renames", old, "HEAD"),
                    review.patch.paths,
                )
            )
        plan = self.commit_plan(review)
        done = touched and (
            plan.empty or self._in_last_commit(replace(review.repo, head=head), review.patch)
        )
        return Progress(
            self.last_commit(root, branch) if done else None,
            *self.unpushed(root, branch),
            len(plan.paths) if touched and not done else 0,
        )

    def push(self, root: Path, expected: str = "") -> Pushed:
        """Push the current branch to its upstream. Never forces and never sets an upstream."""
        repo, upstream = together(
            lambda: self.repo_state(root),
            lambda: self.git.run(
                root, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{upstream}"
            ),
        )
        branch = repo.branch.decode("utf-8", "replace").strip()
        if not branch:
            raise CommitError("HEAD is detached, so there is no branch to push.")
        if expected and branch != expected:
            raise CommitError(
                f"The repository is on {branch} now, but the commit is on {expected}. "
                f"Switch back to {expected} first."
            )
        if upstream.code:
            raise CommitError(
                f"{branch} has no upstream branch yet. Publish it once from your Git client, "
                f"or run git push -u origin {branch}."
            )
        result = self.git.run(repo.root, "push", "--porcelain", timeout=180, prompts=True)
        if result.code:
            detail = result.detail
            if "[rejected]" in detail or "non-fast-forward" in detail or "fetch first" in detail:
                raise CommitError(
                    "The push was refused, because the server has commits you do not have yet. "
                    "Your commit is safe locally. Pull in your Git program first.\n" + detail
                )
            raise CommitError("The push failed. Your commit is safe locally.\n" + detail)
        return Pushed(branch, upstream.stdout.decode("utf-8", "replace").strip(), result.detail)

    def _backup(self, review: Review) -> Path:
        folder = self.data_dir / "backups"
        folder.mkdir(parents=True, exist_ok=True)
        timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        path = folder / f"{timestamp}-{uuid.uuid4().hex[:12]}.zip"
        manifest = {
            "schema": 1,
            "repo": str(review.repo.root),
            "branch": review.repo.branch.decode("utf-8", "replace").strip(),
            "head": review.repo.head.decode("ascii", "replace").strip(),
            "staged": sorted(self._staged(review.repo, review.patch.paths)),
            "patch": review.patch.name,
            "patch_sha256": review.patch.digest,
            "created_utc": timestamp,
            "files": [
                {
                    "path": b.path,
                    "before_sha256": b.digest,
                    "before_mode": b.mode,
                    "after_sha256": a.digest,
                    "after_mode": a.mode,
                    "backup_entry": f"before/{i:06d}.bin" if b.content is not None else None,
                }
                for i, (b, a) in enumerate(zip(review.before, review.after, strict=True))
            ],
        }
        with path.open("xb") as stream:
            with zipfile.ZipFile(
                stream, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=1
            ) as archive:
                archive.writestr("manifest.json", json.dumps(manifest, indent=2))
                archive.writestr("reviewed.patch", review.patch.data)
                for i, file in enumerate(review.before):
                    if file.content is not None:
                        archive.writestr(f"before/{i:06d}.bin", file.content)
            stream.flush()
            os.fsync(stream.fileno())
        return path

    def apply(self, review: Review, known: dict[str, tuple[str, int]] | None = None) -> Applied:
        with repository_lock(self.data_dir, review.repo.root):
            fresh = self.review(review.repo.root, review.patch)
            if not still_reviewed(review, fresh, known):
                raise Outdated(
                    "The files changed since your review. Nothing was applied. Review the new result."
                )
            review = fresh
            try:
                backup = self._backup(review)
            except OSError as exc:
                raise ApplyError(
                    f"Could not save recovery files. Nothing was applied: {exc}"
                ) from exc
            # backup compression takes time; check again immediately before writing
            try:
                state, rules = together(
                    lambda: self.repo_state(review.repo.root),
                    lambda: self.attributes(
                        review.repo.root, review.patch, filters=review.repo.filter_drivers
                    ),
                )
                # the files last, so nothing is asked between this and the write
                changed = (
                    state != review.repo
                    or rules != review.attribute_digest
                    or snapshot(review.repo.root, review.patch.paths) != review.before
                )
            except (OSError, PatchError) as exc:
                raise ApplyError(
                    f"Pre-apply validation failed. Nothing was applied: {exc}", backup
                ) from exc
            if changed:
                raise Outdated(
                    "Repository changed while preparing recovery data. Nothing was applied; run Check again.",
                    backup,
                )
            try:
                result = self.git.apply(
                    review.repo.root,
                    review.patch.data,
                    "--verbose",
                    filters=review.repo.filter_drivers,
                )
                if result.code:
                    raise ApplyError(
                        "Git could not finish applying. Inspect working files and the recovery bundle before retrying.\n"
                        + result.detail,
                        backup,
                    )
                actual = snapshot(review.repo.root, review.patch.paths)
                after_repo = self.repo_state(review.repo.root)
                verified = actual == review.after and after_repo == review.repo
                detail = result.detail
                if not verified:
                    detail += "\nGit reported success, but the final files or repository state differ from the preview. Inspect the repository and recovery bundle."
                return Applied(backup, detail, verified, review)
            except ApplyError:
                raise
            except (OSError, PatchError) as exc:
                raise ApplyError(f"Apply status needs inspection: {exc}", backup) from exc

    def _staged(self, repo: RepoState, paths) -> set[str]:
        if not repo.head:
            return self._listed(repo.root, ("ls-files", "-z"), paths)
        listing = ("diff", "--cached", "--name-only", "-z", "--no-renames", "HEAD")
        return self._listed(repo.root, listing, paths)

    def undo_problem(self, saved: Recovery) -> str:
        """Why an apply cannot be undone, or an empty string."""
        repo = self.repo_state(saved.root)
        if saved.branch != repo.branch.decode("utf-8", "replace").strip() and saved.known:
            now = repo.branch_label
            return f"The repository is on {now} now, but the patch was applied on {saved.branch}."
        paths = saved.paths
        validate_boundaries(repo, paths)
        current = {state.path: state for state in snapshot(repo.root, paths)}
        moved = [p for p in paths if current[p].digest != saved.after[p]]
        if moved:
            if all(current[p].digest == saved.before[p][0] for p in paths):
                return UNDONE
            return f"{_shown(moved)} changed since the patch was applied."
        head = repo.head.decode("ascii", "replace").strip()
        if saved.known and saved.head != head:
            # a repository without commits is compared with an empty tree
            empty = self.git.run(repo.root, "hash-object", "-t", "tree", "--stdin", data=b"")
            base = saved.head or empty.require().stdout.decode().strip()
            changed = self._listed(
                repo.root, ("diff", "--name-only", "-z", "--no-renames", base, "HEAD"), paths
            )
            if changed:
                return "This patch is already committed. Revert the commit in your Git program."
        if not saved.known and head:
            different = self._listed(
                repo.root, ("diff", "--name-only", "-z", "--no-renames", "HEAD"), paths
            )
            untracked = set(paths) - self._listed(repo.root, ("ls-files", "-z"), paths)
            if not different and not any(current[p].content is not None for p in untracked):
                return "This patch is already committed. Revert the commit in your Git program."
        staged = self._staged(repo, paths) - saved.staged
        if staged:
            return f"{_shown(sorted(staged))} is staged. Unstage it first, then undo."
        return ""

    def undo(self, backup: Path) -> Recovery:
        """Put back the exact files from before an apply.

        Only when every file still is as the apply left it and nothing was committed. All
        files are written next to their targets first, so a full disk changes nothing."""
        saved = read_recovery(backup)
        with repository_lock(self.data_dir, saved.root):
            problem = self.undo_problem(saved)
            if problem:
                raise (AlreadyUndone if problem == UNDONE else UndoError)(problem)
            staged: list[tuple[Path, Path | None]] = []
            done: list[tuple[Path, bytes | None, int]] = []
            try:
                for path in saved.paths:
                    target = _safe_target(saved.root, path)
                    content = saved.contents[path]
                    if content is None:
                        staged.append((target, None))
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    temporary = target.with_name(f".patch2repo-{uuid.uuid4().hex[:8]}.tmp")
                    staged.append((target, temporary))
                    temporary.write_bytes(content)
                    temporary.chmod(saved.before[path][1])
                for target, temporary in staged:
                    kept = target.read_bytes() if target.exists() else None
                    mode = stat.S_IMODE(target.stat().st_mode) if kept is not None else 0
                    if temporary is None:
                        target.unlink(missing_ok=True)
                    else:
                        os.replace(temporary, target)
                    done.append((target, kept, mode))
            except OSError as exc:
                for target, kept, mode in reversed(done):
                    if kept is None:
                        target.unlink(missing_ok=True)
                    else:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        target.write_bytes(kept)
                        target.chmod(mode)
                raise UndoError(
                    f"The files could not be put back, so nothing was undone: {exc}"
                ) from exc
            finally:
                for _, temporary in staged:
                    if temporary is not None:
                        temporary.unlink(missing_ok=True)
            for target, _ in staged:
                _remove_empty_folders(target.parent, saved.root)
            left = {state.path: state.digest for state in snapshot(saved.root, saved.paths)}
            if any(left[p] != saved.before[p][0] for p in saved.paths):
                raise UndoError(
                    "The files differ from the recovery copy after undoing. Check them."
                )
        return saved


UNDONE = "This patch is already undone. The files are as they were before it."


class UndoError(PatchError):
    """An apply could not be undone."""


class AlreadyUndone(UndoError):
    """The files are already as they were before the apply."""


@dataclass(frozen=True)
class Recovery:
    """A recovery ZIP: the patch and its files before and after the apply."""

    file: Path
    root: Path
    name: str
    patch: bytes
    branch: str
    head: str
    staged: frozenset[str]
    # written by 1.9 or newer, with branch and commit
    known: bool
    paths: tuple[str, ...]
    before: dict[str, tuple[str | None, int]]
    after: dict[str, str | None]
    contents: dict[str, bytes | None]


def _shown(paths: list[str]) -> str:
    return paths[0] if len(paths) == 1 else f"{paths[0]} and {len(paths) - 1} more"


def _remove_empty_folders(folder: Path, root: Path) -> None:
    """Folders that only existed for the files of the patch, like Git does it."""
    while folder != root and folder.is_relative_to(root):
        try:
            folder.rmdir()
        except OSError:
            return
        folder = folder.parent


def read_recovery(file: Path) -> Recovery:
    try:
        with zipfile.ZipFile(file) as archive:
            manifest = json.loads(archive.read("manifest.json"))
            sizes = sum(info.file_size for info in archive.infolist())
            if sizes > 2 * MAX_TOTAL_BYTES:
                raise UndoError("This recovery copy is too large.")
            contents, before, after = {}, {}, {}
            for entry in manifest["files"]:
                path = safe_path(entry["path"])
                name = entry["backup_entry"]
                data = archive.read(name) if name else None
                digest = hashlib.sha256(data).hexdigest() if data is not None else None
                if digest != entry["before_sha256"]:
                    raise UndoError(f"The recovery copy of {path} is damaged.")
                contents[path] = data
                before[path] = (digest, int(entry.get("before_mode") or 0o644))
                after[path] = entry["after_sha256"]
            return Recovery(
                file,
                Path(manifest["repo"]),
                str(manifest.get("patch", "")),
                archive.read("reviewed.patch"),
                str(manifest.get("branch", "")),
                str(manifest.get("head", "")),
                frozenset(manifest.get("staged", ())),
                "head" in manifest,
                tuple(contents),
                before,
                after,
                contents,
            )
    except FileNotFoundError as exc:
        raise UndoError("The recovery copy of this patch no longer exists.") from exc
    except (OSError, KeyError, TypeError, ValueError, zipfile.BadZipFile) as exc:
        if isinstance(exc, PatchError):
            raise
        raise UndoError(f"The recovery copy could not be read: {exc}") from exc
