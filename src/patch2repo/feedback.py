"""Texts for the author of a patch: review comments, and what an agent needs to fix a problem."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath

from . import cancel
from .engine import eol_hint, snapshot
from .lookup import source_text
from .patch import FileChange, Patch, PatchError

MAX_MESSAGE = 60_000
MAX_ERROR = 12_000
WHOLE_FILE = 160
AROUND = 14
MAX_PLACES = 12

_LANGUAGES = {
    **dict.fromkeys((".cpp", ".cc", ".cxx", ".h", ".hpp", ".hh", ".hxx", ".inl", ".ipp"), "cpp"),
    ".c": "c",
    ".cs": "csharp",
    ".py": "python",
    ".js": "javascript",
    ".ts": "typescript",
    ".sql": "sql",
    ".au3": "autoit",
    ".asm": "asm",
    ".md": "markdown",
    ".json": "json",
    ".xml": "xml",
    ".vcxproj": "xml",
    ".csproj": "xml",
    ".yml": "yaml",
    ".yaml": "yaml",
    ".ps1": "powershell",
    ".sh": "sh",
}
_PLACES = (
    re.compile(r'File "(?P<path>[^"\n]{1,400})", line (?P<line>\d{1,7})'),
    re.compile(
        r"(?m)^\s*(?:\d+>)?\s*(?P<path>(?:[A-Za-z]:)?[^\s:*?\"<>|()][^:*?\"<>|()\n]{0,400}?)"
        r"\((?P<line>\d{1,7})(?:,\d+){0,3}\)\s*:"
    ),
    re.compile(r"\bin (?P<path>(?:[A-Za-z]:)?[^:*?\"<>|\n]{1,400}):\w+ (?P<line>\d{1,7})"),
    re.compile(r"(?P<path>(?:[A-Za-z]:)?[^\s:*?\"<>|()]{1,400}\.\w{1,8}):(?P<line>\d{1,7})\b"),
)
_LOOKS_BROKEN = re.compile(
    r"(?i)\b(?:error|fatal|failed|exception|traceback|undefined reference|unresolved external"
    r"|warning [a-z]+\d+|assertion|segmentation fault|fehler)\b"
)


@dataclass(frozen=True)
class Remark:
    """A review comment on lines of one side of the comparison."""

    path: str
    line: int
    last: int
    text: str
    after: bool = True
    code: str = ""
    scope: str = ""

    @property
    def where(self) -> str:
        lines = f"line {self.line}" if self.line == self.last else f"lines {self.line}-{self.last}"
        return lines if self.after else f"old {lines}"


@dataclass(frozen=True)
class Subject:
    """What a message is about."""

    patch: str
    repository: str = ""
    branch: str = ""
    commit: str = ""
    title: str = ""
    # review, applied, committed or pushed
    stage: str = "review"

    def place(self) -> str:
        parts = [f"`{self.repository}`"] if self.repository else []
        if self.branch:
            parts.append(f"branch `{self.branch}`")
        if self.commit:
            parts.append(f"commit `{self.commit}`")
        return ", ".join(parts)


def dump_remarks(remarks) -> list[dict]:
    return [asdict(remark) for remark in remarks]


def load_remarks(rows) -> list[Remark]:
    found = []
    for row in rows if isinstance(rows, list) else ():
        try:
            found.append(
                Remark(
                    str(row["path"]),
                    int(row["line"]),
                    int(row["last"]),
                    str(row["text"]),
                    row.get("after") is not False,
                    str(row.get("code", "")),
                    str(row.get("scope", "")),
                )
            )
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
    return found


def moved(remark: Remark, lines: list[str]) -> Remark:
    """The remark at its new place, after the patch was edited."""
    wanted = remark.code.split("\n")
    size = len(wanted)
    spots = [i for i in range(len(lines) - size + 1) if lines[i : i + size] == wanted]
    if not spots:
        return remark
    first = min(spots, key=lambda i: abs(i + 1 - remark.line)) + 1
    return Remark(
        remark.path, first, first + size - 1, remark.text, remark.after, remark.code, remark.scope
    )


def language(path: str) -> str:
    return _LANGUAGES.get(PurePosixPath(path).suffix.casefold(), "")


def fenced(text: str, kind: str = "") -> str:
    longest = max((len(run) for run in re.findall(r"`{3,}", text)), default=2)
    fence = "`" * (longest + 1)
    return f"{fence}{kind}\n{text.rstrip()}\n{fence}"


def _dedent(text: str) -> str:
    lines = text.expandtabs(4).split("\n")
    margin = min((len(s) - len(s.lstrip()) for s in lines if s.strip()), default=0)
    return "\n".join(line[margin:].rstrip() for line in lines)


def _state(subject: Subject) -> str:
    if subject.stage == "review":
        return "I have not applied the patch yet, so send me a new version of the whole patch."
    done = {"applied": "applied but not committed", "committed": "applied and committed"}
    return (
        f"The patch is already {done.get(subject.stage, 'applied, committed and pushed')}, "
        "so send me a new patch that builds on it."
    )


def remarks_message(remarks: list[Remark], subject: Subject) -> str:
    """All review comments as one message."""
    count = "a comment" if len(remarks) == 1 else f"{len(remarks)} comments"
    head = f"I reviewed your patch `{subject.patch}` and have {count}."
    if subject.repository:
        head = f"I reviewed your patch `{subject.patch}` for {subject.place()} and have {count}."
    parts = [head]
    for number, remark in enumerate(remarks, 1):
        where = f"`{remark.path}`, {remark.where}"
        if remark.scope:
            where += f", in `{remark.scope}`"
        lines = [f"{number}. {where}"]
        if remark.code.strip():
            lines += ["", _indent(fenced(_dedent(remark.code), language(remark.path)))]
        lines += ["", _indent(remark.text.strip())]
        parts.append("\n".join(lines))
    parts.append(
        "Answer my questions, and change the code where a comment asks for it. " + _state(subject)
    )
    return "\n\n".join(parts) + "\n"


def _indent(text: str) -> str:
    return "\n".join(f"   {line}" if line else "" for line in text.split("\n"))


# problems


def looks_like_error(text: str) -> bool:
    """Whether copied text is probably output of a failed build or program."""
    return 0 < len(text) < 400_000 and bool(_LOOKS_BROKEN.search(text[:100_000]))


def without_folders(text: str, root: Path | None) -> str:
    """Paths relative to the repository, and no name of the user's home folder."""
    folders = [(str(root), "")] if root else []
    folders.append((str(Path.home()), "~"))
    for folder, short in folders:
        if len(folder) < 4:
            continue
        spelled = re.escape(folder.replace("\\", "/")).replace("/", r"[\\/]")
        text = re.sub(rf"(?i){spelled}(?=[\\/]|$)" + (r"[\\/]?" if not short else ""), short, text)
    return text


def places(text: str, known: list[str], root: Path | None = None) -> list[tuple[str, int]]:
    """(path, line) of every file in the repository that an error names, in order."""
    text = without_folders(text[:200_000], root)
    by_name: dict[str, list[str]] = {}
    for path in known:
        by_name.setdefault(PurePosixPath(path).name.casefold(), []).append(path)

    def resolve(name: str) -> str:
        parts = [p for p in name.strip().replace("\\", "/").split("/") if p not in ("", ".")]
        if not parts:
            return ""
        found = by_name.get(parts[-1].casefold(), [])
        for size in range(len(parts), 0, -1):
            tail = "/".join(parts[-size:]).casefold()
            matches = [
                p for p in found if p.casefold() == tail or p.casefold().endswith(f"/{tail}")
            ]
            if len(matches) == 1:
                return matches[0]
            if matches:
                exact = [p for p in matches if p.casefold() == tail]
                return exact[0] if exact else ""
        return ""

    hits: list[tuple[int, str, int]] = []
    position = 0
    for row in text.split("\n"):
        fields = row.split("\t")
        # a row copied from the Error List of Visual Studio
        for name, number in zip(fields, fields[1:], strict=False):
            if re.search(r"\.\w{1,8}$", name.strip()) and number.strip().isdigit():
                hits.append((position, resolve(name), int(number)))
        if len(row) < 3000:
            for pattern in _PLACES:
                for match in pattern.finditer(row):
                    hits.append(
                        (position + match.start(), resolve(match["path"]), int(match["line"]))
                    )
        position += len(row) + 1
    seen: dict[tuple[str, int], None] = {}
    for _, path, line in sorted(hits, key=lambda h: h[0]):
        if path and line > 0:
            seen.setdefault((path, line))
    return list(seen)[:MAX_PLACES]


def _numbered(lines: list[str], ranges, marked=()) -> str:
    width = len(str(max((end for _, end in ranges), default=1)))
    shown = []
    for start, end in ranges:
        if shown:
            shown.append("   …")
        for number in range(start, end + 1):
            mark = ">" if number in marked else " "
            shown.append(f"{mark} {number:>{width}}  {lines[number - 1]}".rstrip())
    return "\n".join(shown)


def _merge(ranges, count: int) -> list[tuple[int, int]]:
    merged: list[list[int]] = []
    for start, end in sorted((max(1, a), min(count, b)) for a, b in ranges):
        if start > end:
            continue
        if merged and start <= merged[-1][1] + 3:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(a, b) for a, b in merged]


def excerpt(text: str, wanted: list[tuple[int, int]], marked=()) -> str:
    """Numbered lines around some places. Short files are shown completely."""
    lines = text.rstrip("\n").split("\n")
    if len(lines) <= WHOLE_FILE:
        ranges = [(1, len(lines))]
    else:
        ranges = _merge([(a - AROUND, b + AROUND) for a, b in wanted], len(lines))
    return _numbered(lines, ranges, marked)


@dataclass(frozen=True)
class Hunk:
    start: int
    text: str
    old: tuple[str, ...]


def hunks(change: FileChange) -> list[Hunk]:
    if change.binary:
        return []
    text = source_text(change.raw) or ""
    found = []
    for part in re.split(r"(?m)^(?=@@ -\d)", text)[1:]:
        lines = part.rstrip("\n").split("\n")
        start = re.match(r"@@ -(\d+)", lines[0])
        old = tuple(line[1:] for line in lines[1:] if line[:1] in (" ", "-", ""))
        found.append(Hunk(int(start[1]), part.rstrip("\n"), old))
    return found


def locate(hunk: Hunk, lines: list[str]) -> int:
    """The line where a hunk most likely belongs now, even if the code moved."""
    spots: dict[str, list[int]] = {}
    for i, line in enumerate(lines, 1):
        spots.setdefault(line.strip(), []).append(i)
    votes: Counter[int] = Counter()
    for i, line in enumerate(hunk.old):
        found = spots.get(line.strip(), []) if len(line.strip()) > 3 else []
        if len(found) <= 12:
            votes.update(position - i for position in found)
    if not votes:
        return max(1, min(hunk.start, len(lines)))
    most = max(votes.values())
    return max(
        1, min((s for s, n in votes.items() if n == most), key=lambda s: abs(s - hunk.start))
    )


def _failing(patch: Patch, detail: str) -> dict[int, set[int]]:
    """Files Git complains about, by index, with the old lines of the hunks that failed."""
    found: dict[int, set[int]] = {}
    for i, change in enumerate(patch.files):
        for path in change.paths:
            for match in re.finditer(rf"patch failed: {re.escape(path)}:(\d+)", detail):
                found.setdefault(i, set()).add(int(match[1]))
            if re.search(rf"(?m)^error: (?:\S+ )?{re.escape(path)}: ", detail):
                found.setdefault(i, set())
    return found


def _repository(engine, root: Path) -> tuple[str, str]:
    head = engine.git.run(root, "log", "-1", "--format=%h %s")
    branch = engine.git.run(root, "symbolic-ref", "--quiet", "--short", "HEAD")
    commit = head.stdout.decode("utf-8", "replace").strip() if not head.code else ""
    return branch.stdout.decode("utf-8", "replace").strip(), commit


def _facts(subject: Subject, commit: str, dirty: list[str]) -> str:
    rows = [f"- Repository: {subject.place()}"]
    if " " in commit:
        rows[0] += f" ({commit.split(' ', 1)[1][:90]})"
    if subject.title:
        rows.append(f"- The patch is about: {subject.title}")
    if dirty:
        shown = ", ".join(f"`{p}`" for p in dirty[:12])
        more = f" and {len(dirty) - 12} more" if len(dirty) > 12 else ""
        rows.append(f"- Changes that are not committed yet: {shown}{more}")
    return "\n".join(rows)


def _join(parts: list[str]) -> str:
    """The parts up to the size limit. The last one always stays."""
    *body, end = parts
    size, kept = len(end), []
    for i, part in enumerate(body):
        size += len(part) + 2
        if size > MAX_MESSAGE:
            kept.append(f"({len(body) - i} more sections were left out because of their length.)")
            break
        kept.append(part)
    return "\n\n".join([*kept, end]) + "\n"


def misfit_message(engine, root: Path, patch: Patch, subject: Subject, error: str = "") -> str:
    """Why a patch does not fit, with the parts that fail and the code as it is now."""
    from dataclasses import replace

    branch, commit = _repository(engine, root)
    subject = replace(subject, branch=branch, commit=commit.split(" ", 1)[0])
    detail, before = error, ()
    try:
        repo = engine.repo_state(root)
        before = snapshot(repo.root, patch.paths)
        status, found = engine.checks(repo.root, patch, repo.filter_drivers)
        if status == "conflict":
            hint = eol_hint(patch, before)
            detail = found + (f"\n{hint}" if hint else "")
        dirty = list(engine.local_changes(repo, before))
    except (PatchError, OSError) as exc:
        detail, dirty = detail or str(exc), []
    states = {state.path: state.content for state in before}
    detail = without_folders(detail.strip(), root)
    failing = _failing(patch, detail)
    parts = [
        f"Your patch `{subject.patch}` does not fit my repository. Make a new version of it for "
        "the code as it is now.",
        _facts(subject, commit, dirty),
        "## Error\n\n" + fenced(detail[:MAX_ERROR] or "No details are available.", "text"),
    ]
    shown = failing or {i: set() for i in range(min(3, len(patch.files)))}
    for index, starts in shown.items():
        cancel.check()
        change = patch.files[index]
        path = change.old or change.path
        section = [f"## `{path}`"]
        found = hunks(change)
        bad = [h for h in found if h.start in starts] or found[:3]
        text = source_text(states.get(path))
        if states.get(path) is None:
            section.append(
                "This file already exists in my repository."
                if change.kind == "Added" and any(states.get(p) for p in change.paths)
                else "This file does not exist in my repository."
            )
        elif text is None:
            section.append("This file is binary or larger than 2 MiB.")
        if bad:
            section.append("The part of the patch that does not match:")
            section.append(fenced("\n".join(h.text for h in bad), "diff"))
        if text is not None:
            lines = text.split("\n")
            wanted = [(at, at + len(h.old)) for h in bad for at in [locate(h, lines)]]
            section.append("My file now:")
            section.append(fenced(excerpt(text, wanted), language(path)))
        parts.append("\n\n".join(section))
    if failing and len(failing) < len(patch.files):
        fine = [f"`{c.path}`" for i, c in enumerate(patch.files) if i not in failing]
        more = f" and {len(fine) - 20} more" if len(fine) > 20 else ""
        parts.append("Git has no complaint about: " + ", ".join(fine[:20]) + more)
    parts.append(
        "Keep what the patch is meant to do. Send me the whole patch again, including the files "
        "that already fit."
    )
    return _join(parts)


def problem_message(
    engine, root: Path, patch: Patch, subject: Subject, description: str
) -> tuple[str, int]:
    """A failed build or another problem after the patch, with the code it names.

    Returns the message and the number of places in the code that were found."""
    from dataclasses import replace

    branch, commit = _repository(engine, root)
    subject = replace(subject, branch=branch, commit=commit.split(" ", 1)[0])
    listing = engine.git.run(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard")
    known = [p for p in listing.stdout.decode("utf-8", "replace").split("\0") if p]
    known = list(dict.fromkeys([*patch.paths, *known]))
    description = description.strip()
    found = places(description, known, root)
    applied = subject.stage != "review"
    parts = [
        f"I applied your patch `{subject.patch}` and there is a problem. Find the cause and fix it."
        if applied
        else f"There is a problem with your patch `{subject.patch}`. I have not applied it yet.",
        _facts(subject, commit, []),
        "## Problem\n\n"
        + fenced(without_folders(description, root)[:MAX_ERROR] or "No description.", "text"),
    ]
    marked: dict[str, set[int]] = {}
    for path, line in found:
        marked.setdefault(path, set()).add(line)
    touched = {c.path: c for c in patch.files}
    for path, lines in marked.items():
        cancel.check()
        try:
            content = snapshot(root, (path,))[0].content
        except (PatchError, OSError):
            continue
        text = source_text(content)
        if text is None:
            continue
        note = " (changed by the patch)" if path in touched else ""
        shown = excerpt(text, [(n, n) for n in lines], lines)
        parts.append(f"## `{path}`{note}\n\n" + fenced(shown, language(path)))
    chosen = [touched[p] for p in marked if p in touched] or list(patch.files)
    diff = [source_text(c.raw) or "" for c in chosen if not c.binary]
    changes = "\n".join(text.rstrip("\n") for text in diff)
    if len(changes) > MAX_MESSAGE // 2:
        changes = changes[: MAX_MESSAGE // 2].rsplit("\n", 1)[0] + "\n…"
    if changes:
        parts.append("## What the patch changes\n\n" + fenced(changes, "diff"))
    others = [f"`{c.path}`" for c in patch.files if c not in chosen]
    if others:
        more = f" and {len(others) - 20} more" if len(others) > 20 else ""
        parts.append("The patch also changes: " + ", ".join(others[:20]) + more)
    parts.append(_state(subject))
    return _join(parts), len(found)
