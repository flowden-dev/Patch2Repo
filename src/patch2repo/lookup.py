"""Answers questions about a name in a patch: where it is declared and where it is used.

Works on the repository as it is after the patch. Files of the patch come from the
review, all others from the working folder, which is only read."""

from __future__ import annotations

import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath

from . import cancel
from .diff import decode, line_changes
from .symbols import CodeFile, Declaration, family, is_keyword

MAX_SOURCE_BYTES = 2 * 1024 * 1024
MAX_FILES = 400
MAX_REFERENCES = 500
TIME_LIMIT = 6.0
CACHED_FILES = 160
_NATIVE = (".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx", ".inl", ".ipp", ".tpp")


@dataclass(frozen=True)
class Place:
    """A name on screen: the file, the side of the comparison, the line and the column."""

    path: str
    line: int
    column: int
    after: bool = True


@dataclass(frozen=True)
class Reference:
    path: str
    line: int
    column: int
    length: int
    text: str
    scope: str = ""
    # the patch adds or changes this line
    changed: bool = False
    declaration: bool = False


@dataclass(frozen=True)
class Found:
    """Everything known about a name. `declarations` starts with the best match."""

    name: str
    declarations: tuple[Declaration, ...] = ()
    references: tuple[Reference, ...] = ()
    in_text: int = 0
    # places in files of another language
    elsewhere: int = 0
    limited: bool = False
    # why there is nothing to look up
    problem: str = ""
    # a local name that only exists before the patch is read from the old file
    after: bool = True

    @property
    def files(self) -> int:
        return len({u.path for u in self.references})

    @property
    def untouched(self) -> tuple[Reference, ...]:
        """Places the patch leaves as they are. A forgotten caller would be one of them.

        A declaration belongs to them only while the patch changes another one, such as a
        definition without its header."""
        both = any(d.changed for d in self.declarations)
        return tuple(u for u in self.references if not u.changed and (both or not u.declaration))


def added_lines(before: str, after: str) -> frozenset[int]:
    """Line numbers of the new text that the old text does not have."""
    return frozenset(
        line
        for _, _, start, end in line_changes(before, after)
        for line in range(start + 1, end + 1)
    )


def source_text(content: bytes | None) -> str | None:
    """Decoded text with plain line ends, or None for files that are not readable code."""
    if content is None or len(content) > MAX_SOURCE_BYTES:
        return None
    if b"\0" in content and not content.startswith((b"\xff\xfe", b"\xfe\xff")):
        return None
    return decode(content, "Auto")[0].replace("\r\n", "\n")


class Workspace:
    """The repository with the patch on top. Safe to use from one background job at a time."""

    def __init__(self, git, review):
        self.git = git
        self.root: Path = review.repo.root
        self.before = {s.path: s.content for s in review.before}
        self.after = {s.path: s.content for s in review.after}
        self._cache: OrderedDict[tuple[str, bool], CodeFile | None] = OrderedDict()
        self._added: dict[tuple[str, bool], frozenset[int]] = {}
        self._mentions: dict[str, list[str]] = {}
        self._lock = threading.Lock()

    # files

    def content(self, path: str, after: bool = True) -> bytes | None:
        side = self.after if after else self.before
        if path in side:
            return side[path]
        target = self.root.joinpath(*path.split("/"))
        try:
            if target.stat().st_size > MAX_SOURCE_BYTES:
                return None
            return target.read_bytes()
        except (OSError, ValueError):
            return None

    def file(self, path: str, after: bool = True) -> CodeFile | None:
        # files outside the patch are the same on both sides
        key = (path, after or path not in self.before)
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        cancel.check()
        text = source_text(self.content(path, after))
        found = CodeFile(path, text) if text is not None else None
        self._cache[key] = found
        while len(self._cache) > CACHED_FILES:
            self._cache.popitem(last=False)
        return found

    def added(self, path: str) -> frozenset[int]:
        """Lines of a patched file that the patch adds or changes."""
        return self._difference(path, self.before, self.after)

    def removed(self, path: str) -> frozenset[int]:
        """Lines of the old file that the patch removes or changes."""
        return self._difference(path, self.after, self.before)

    def _difference(self, path: str, old: dict, new: dict) -> frozenset[int]:
        if path not in new:
            return frozenset()
        key = (path, new is self.after)
        if key not in self._added:
            text = source_text(new[path]) or ""
            if old.get(path) is None:
                self._added[key] = frozenset(range(1, text.count("\n") + 2))
            else:
                self._added[key] = added_lines(source_text(old[path]) or "", text)
        return self._added[key]

    def mentions(self, name: str, any_case: bool = False) -> list[str]:
        """Paths of the files that contain a name, found with git grep."""
        if name in self._mentions:
            return self._mentions[name]
        word = name.lstrip("$")
        result = self.git.run(
            self.root,
            "-c",
            "submodule.recurse=false",
            "grep",
            "--no-color",
            "--untracked",
            "--full-name",
            "-IlzwFi" if any_case else "-IlzwF",
            "-e",
            word,
            "--",
        )
        found = []
        if result.code == 0:
            names = result.stdout.decode("utf-8", "replace").split("\0")
            found = [n for n in names if n and n not in self.after and n not in self.before]
        elif result.code != 1:
            result.require()
        needle = word.casefold()
        for path in self.after:
            text = source_text(self.after[path])
            if text is not None and needle in text.casefold():
                found.append(path)
        self._mentions[name] = found
        return found

    # questions

    def describe(self, place: Place) -> Found:
        """The declaration of the name at a place, for a quick look."""
        with self._lock:
            return self._describe(place)

    def find(self, place: Place) -> Found:
        """The declarations and every reference of the name at a place."""
        with self._lock:
            found = self._describe(place)
            if found.problem:
                return found
            return self._with_references(found, self.file(place.path, place.after))

    def _describe(self, place: Place) -> Found:
        file = self.file(place.path, place.after)
        if file is None or not file.family:
            return Found("", problem="language")
        name, offset = file.word_at(place.line, place.column)
        if not name:
            return Found("", problem="word")
        if is_keyword(name, file.path):
            return Found(name, problem="keyword")
        found, limited = self._ranked(file, name, offset, place.after)
        local = bool(found and found[0].local)
        marked = tuple(self._mark(d) for d in found)
        return Found(name, marked, limited=limited, after=place.after or not local)

    def _mark(self, declaration: Declaration) -> Declaration:
        changed = not declaration.removed and declaration.line in self.added(declaration.path)
        return replace(declaration, changed=changed)

    def _mentioned(self, name: str, file: CodeFile) -> list[str]:
        return self.mentions(name, file.family in ("autoit", "sql", "asm"))

    def _ordered(self, paths, origin: CodeFile) -> list[str]:
        """Files most likely to declare a name come first."""
        included = _included(origin)
        folder = PurePosixPath(origin.path).parent

        def weight(path: str):
            place = PurePosixPath(path)
            return (
                path != origin.path,
                path not in self.after,
                place.name.casefold() not in included,
                place.parent != folder,
                place.suffix.casefold() not in (".h", ".hpp", ".hh", ".hxx"),
                path.count("/"),
                path,
            )

        return sorted((p for p in paths if family(p)), key=weight)

    def _ranked(self, file: CodeFile, name: str, offset: int, after: bool):
        """Matching declarations, best first, and whether the search stopped early."""
        context = self._context(file, name, offset, after)
        own = [d for d in file.declarations(name) if d.local]
        local = [d for d in own if d.local[0] <= offset < d.local[1] and not context.member]
        if local:
            earlier = [d for d in local if d.at <= offset] or local
            # the closest one before the name, or the name's own declaration
            return [max(earlier, key=lambda d: d.at)], False
        started = time.monotonic()
        ordered = self._ordered(self._mentioned(name, file), file)
        found: list[Declaration] = []
        limited = len(ordered) > MAX_FILES
        for path in ordered[:MAX_FILES]:
            if time.monotonic() - started > TIME_LIMIT:
                limited = True
                break
            other = self.file(path)
            if other is not None and self._same_language(file, other):
                found += [d for d in other.declarations(name) if not d.local]
        if not after or not found:
            # the patch may have removed it
            old = self.file(file.path, False)
            kept = {(d.kind, d.container) for d in found if d.path == file.path}
            for d in old.declarations(name) if old is not None else ():
                if not d.local and (d.kind, d.container) not in kept:
                    found.append(replace(d, removed=True))
        exact = next((d for d in found if (d.path, d.at) == (file.path, offset)), None)
        if exact is not None and exact.removed is not after:
            # asked at a declaration: the others are the same name in the same class
            same = [d for d in found if (d.kind, d.container) == (exact.kind, exact.container)]
            same.sort(key=lambda d: (d is not exact, d.path not in self.after, d.path, d.line))
            return self._share_docs(same)[:40], limited
        scored = [(context.score(d, self), d) for d in found]
        if not scored:
            return [], limited
        best = max(score for score, _ in scored)
        kept = [(score, d) for score, d in scored if score >= best - 200]
        kept.sort(key=lambda pair: (-pair[0], pair[1].path, pair[1].line))
        return self._share_docs([d for _, d in kept])[:40], limited

    @staticmethod
    def _same_language(a: CodeFile, b: CodeFile) -> bool:
        if a.family != b.family:
            return False
        groups = (
            (".js", ".jsx", ".ts", ".tsx", ".mjs"),
            (".cs",),
            (".java", ".kt"),
            (".go",),
            (".rs",),
            (".swift",),
        )
        sides = [next((g for g in groups if f.suffix in g), ()) for f in (a, b)]
        return sides[0] == sides[1]

    @staticmethod
    def _share_docs(found: list[Declaration]) -> list[Declaration]:
        """A function described in its header shows that text at its definition too."""
        docs: dict[tuple[str, str], str] = {}
        for d in found:
            if d.doc:
                docs.setdefault((d.kind, d.container), d.doc)
        return [replace(d, doc=d.doc or docs.get((d.kind, d.container), "")) for d in found]

    def _context(self, file: CodeFile, name: str, offset: int, after: bool) -> Context:
        text = file.masked
        head = text[max(0, offset - 300) : offset]
        qualifier = re.search(r"([\w>]+)\s*(::)\s*$", head)
        access = re.search(r"([\w$)\]]*)\s*(?:\.|->|\?\.)\s*$", head)
        around = file.around(offset)
        owner = ""
        for scope in around:
            owner = scope.owner or (scope.short if scope.kind == "class" else owner)
        receiver, types = "", frozenset()
        if qualifier:
            begin = file.qualifier_start(offset - len(head) + qualifier.start(2))
            types = frozenset(re.findall(r"\w+", text[begin:offset]))
        elif access:
            receiver = access[1]
            if receiver in ("this", "self", "cls", "Me", "base", "super", ""):
                types = frozenset({owner}) if owner else frozenset()
            elif receiver.isidentifier():
                types = self._types_of(file, receiver, offset, after)
        return Context(
            file.path,
            offset,
            owner,
            bool(access) and receiver not in ("",),
            bool(qualifier),
            types,
            _included(file),
        )

    def _types_of(self, file: CodeFile, receiver: str, offset: int, after: bool) -> frozenset:
        """Words of a variable's type, to pick the class its member belongs to."""
        found = file.declarations(receiver)
        near = [d for d in found if d.local and d.local[0] <= offset < d.local[1]]
        found = near or [d for d in found if not d.local]
        if not found:
            for path in self._ordered(self._mentioned(receiver, file), file)[:12]:
                other = self.file(path)
                if other is not None and path != file.path:
                    found += [d for d in other.declarations(receiver) if not d.local]
        words: set[str] = {receiver}
        for d in found[:6]:
            words |= set(re.findall(r"\w+", d.signature))
        return frozenset(words - {"const", "static", "std", "auto", "var", "let"})

    @classmethod
    def _related(cls, a: CodeFile, b: CodeFile) -> bool:
        """C and C++ call assembler code and the other way round."""
        native = {"c", "asm"}
        return cls._same_language(a, b) or (
            {a.family, b.family} == native
            and all(f.family == "asm" or f.suffix in _NATIVE for f in (a, b))
        )

    def _with_references(self, found: Found, origin: CodeFile | None) -> Found:
        best = found.declarations[0] if found.declarations else None
        local = best.local if best is not None and not best.removed else None
        name = found.name
        started = time.monotonic()
        declared = {(d.path, d.at) for d in found.declarations if not d.removed}
        references: list[Reference] = []
        in_text, elsewhere, limited = 0, 0, found.limited
        paths = [best.path] if local else sorted(p for p in self._mentions[name] if family(p))
        for path in paths:
            if len(references) >= MAX_REFERENCES or time.monotonic() - started > 2 * TIME_LIMIT:
                limited = True
                break
            file = self.file(path, found.after)
            if file is None:
                continue
            hits = file.occurrences(name)
            if origin is not None and not self._related(origin, file):
                elsewhere += len(hits)
                continue
            added = self.added(path) if found.after else self.removed(path)
            if local:
                hits = [at for at in hits if local[0] <= at < local[1]]
            else:
                in_text += len(file.pattern(name).findall(file.text)) - len(hits)
            for at in hits[: MAX_REFERENCES - len(references) + 1]:
                line = file.line_of(at)
                scopes = [s for s in file.around(at) if s.kind == "function"]
                references.append(
                    Reference(
                        path,
                        line,
                        at - file.offset(line),
                        len(name),
                        file.line_text(line),
                        scopes[-1].name if scopes else "",
                        line in added,
                        (path, at) in declared,
                    )
                )
        limited = limited or len(references) > MAX_REFERENCES
        return replace(
            found,
            references=tuple(references[:MAX_REFERENCES]),
            in_text=in_text,
            elsewhere=elsewhere,
            limited=limited,
        )


def _included(file: CodeFile) -> frozenset[str]:
    return frozenset(
        PurePosixPath(p.replace("\\", "/")).name.casefold()
        for p in re.findall(r'(?m)^[ \t]*#[ \t]*include[ \t]*[<"]([^>"]+)', file.text)
    )


@dataclass(frozen=True)
class Context:
    """What the code around a name says about it."""

    path: str
    offset: int
    owner: str
    member: bool
    qualified: bool
    types: frozenset[str]
    included: frozenset[str]

    def score(self, d: Declaration, workspace: Workspace) -> int:
        score = 0
        if self.qualified or self.member:
            if d.container and d.container in self.types:
                score += 500
            elif self.member:
                score += 100 if d.container else -100
        elif self.owner and d.container == self.owner:
            score += 400
        elif d.kind == "field" and d.container:
            # a plain name can only be a member of the class around it
            score -= 250
        if d.path == self.path:
            score += 60
        if d.path in workspace.after:
            score += 30
        name = PurePosixPath(d.path)
        if name.name.casefold() in self.included:
            score += 50
        if name.parent == PurePosixPath(self.path).parent:
            score += 20
        if d.definition:
            score += 15
        if d.kind == "class":
            score += 10
        if d.weak:
            score -= 300
        return score
