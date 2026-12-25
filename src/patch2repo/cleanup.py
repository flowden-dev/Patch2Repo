"""Finds the comments a patch adds and takes them out without touching the code.

Two readers have to agree that something is a comment: Pygments and the reader in
`symbols.py`. After the removal both sides must still hold exactly the same code."""

from __future__ import annotations

import ast
import difflib
import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from pygments import lex
from pygments.lexers import get_lexer_by_name, get_lexer_for_filename
from pygments.token import Comment
from pygments.util import ClassNotFound

from . import cancel
from .diff import MAX_SYNTAX_BYTES, line_changes
from .edits import Editable, edit_blocker, editable
from .patch import PatchError
from .symbols import CodeFile, clean_comment, family

# comments that compilers, linters and other tools act on
_WORKING = re.compile(
    r"""(?ix)
    ^\#! | coding[:=]\s*[-\w.]+ | \btype:\s*ignore | ^\#\s*type: | \bnoqa\b | \bno[ -]?lint | \bfmt:\s*\w
    | \b(?:pylint|ruff|mypy|pyright|flake8|isort|yapf|black|bandit|nosec|pragma|clang-format|clang-tidy
        |cppcheck|coverity|eslint|jshint|jslint|prettier|tslint|stylelint|istanbul|c8|v8|webpack\w*
        |shellcheck|rubocop|hadolint|yamllint|swiftlint|ktlint|checkstyle|resharper|region|endregion
        |iwyu|language|codespell|gcov\w*|lcov\w*|lgtm|sonar\w*)\b\s*[:=\-\[(]
    | //\s*\#?(?:end)?region\b | \#\s*(?:end)?region\b | \bfall[ -]?(?:s\s)?thr(?:ough|u)\b
    | \biwyu\s+pragma | @ts-\w+ | sourcemappingurl= | @(?:jsx|flow|preserve|license)\b
    | spdx-license-identifier | \bcopyright\b | ^\#\s*requires\b | ^\#\s*syntax=
    | \b(?:clang-format|autopep8|yapf|swift-format)\s*:?\s*(?:on|off|disable|enable)\b
    | \bresharper\s+(?:disable|restore|once)\b | \b(?:cspell|spell-checker)\s*:
    | ^<!--\s*\[if | <!\[endif\] | ^\s*;\s*(?:==>|\#) | lint:
    """
)
_SQL_HINT = re.compile(r"/\*[!+]|--\+")
_WORDS_ONLY = (".md", ".markdown", ".rst", ".txt", ".adoc", ".json", ".patch", ".diff")
_XML = (".vcxproj", ".filters", ".props", ".targets", ".csproj", ".resx", ".xaml", ".natvis")
_SAME = 0.6


@dataclass(frozen=True)
class NewComment:
    start: int
    end: int
    line: int
    last: int
    text: str


@dataclass(frozen=True)
class FileComments:
    """The new comments of one file of a patch."""

    index: int
    path: str
    source: Editable
    comments: tuple[NewComment, ...] = field(default=())


def _lexer(path: str):
    options = {"stripnl": False, "ensurenl": False}
    suffix = PurePosixPath(path).suffix.casefold()
    if suffix in _WORDS_ONLY and not family(path):
        return None
    if suffix in _XML:
        return get_lexer_by_name("xml", **options)
    if family(path) == "c" and suffix in (".h", ".hh", ".hxx", ".inl", ".ipp", ".tpp", ".tcc"):
        return get_lexer_by_name("cpp", **options)
    try:
        return get_lexer_for_filename(path, **options)
    except ClassNotFound:
        return None


def comment_spans(path: str, text: str) -> list[tuple[int, int]] | None:
    """Where the comments of a file are, or None when the file type is not known."""
    lexer = _lexer(path)
    if lexer is None:
        return None
    # a comment at the very end is only recognized with a line end
    source = text if text.endswith("\n") else f"{text}\n"
    reader = CodeFile(path, source) if family(path) else None
    runs: list[list[int]] = []
    position = 0
    joins = False
    for token, value in lex(source, lexer):
        if source[position : position + len(value)] != value:
            return None
        begin, position = position, position + len(value)
        real = (
            token in Comment
            and token not in Comment.Preproc
            and token not in Comment.PreprocFile
            # code between #if 0 and #endif
            and not (token is Comment and family(path) == "c")
        )
        if real and joins and token not in Comment.Single:
            runs[-1][1] = position
        elif real:
            runs.append([begin, position])
        # some lexers split a block comment into several parts
        joins = real and token not in Comment.Single
    if position != len(source):
        return None
    spans = []
    for begin, end in runs:
        value = source[begin:end]
        begin += len(value) - len(value.lstrip())
        end -= len(value) - len(value.rstrip())
        if begin < end and (reader is None or not reader.code[begin:end].strip()):
            spans.append((begin, end))
    return spans


def _key(text: str) -> str:
    return " ".join(clean_comment(text).split()).casefold()


def _line(text: str, offset: int) -> int:
    return text.count("\n", 0, offset)


def new_comments(path: str, before: str, after: str) -> tuple[NewComment, ...]:
    """Comments that only the new text has. Moved and reworded comments are old ones."""
    if max(len(before), len(after)) > MAX_SYNTAX_BYTES:
        return ()
    spans = comment_spans(path, after)
    if not spans:
        return ()
    changes = line_changes(before, after)
    block_of = {
        line: i for i, (_, _, begin, end) in enumerate(changes) for line in range(begin, end)
    }
    lines = after.split("\n")
    added = []
    for begin, end in spans:
        first, last = _line(after, begin), _line(after, end - 1)
        if all(n in block_of or not lines[n].strip() for n in range(first, last + 1)):
            if first in block_of:
                added.append((begin, end, first, last, block_of[first]))
    # comments that disappeared from the old text
    gone: list[list] = []
    if before:
        removed = {
            line: i for i, (begin, end, _, _) in enumerate(changes) for line in range(begin, end)
        }
        for begin, end in comment_spans(path, before) or ():
            first = _line(before, begin)
            if first in removed:
                gone.append([_key(before[begin:end]), removed[first]])
    fresh = []
    for item in added:
        key = _key(after[item[0] : item[1]])
        match = next((g for g in gone if g[0] == key), None)
        if match is not None:
            gone.remove(match)
        else:
            fresh.append((*item, key))
    result = []
    for begin, end, first, last, block, key in fresh:
        near = [g for g in gone if g[1] == block and key]
        scored = [(difflib.SequenceMatcher(None, g[0], key).ratio(), i) for i, g in enumerate(near)]
        score, index = max(scored, default=(0.0, -1))
        if score >= _SAME:
            gone.remove(near[index])
            continue
        text = after[begin:end]
        if _WORKING.search(text) or (family(path) == "sql" and _SQL_HINT.match(text)):
            continue
        shown = clean_comment(text) or text
        result.append(NewComment(begin, end, first + 1, last + 1, shown))
    return tuple(result)


def without(path: str, before: str, text: str, comments) -> str:
    """The text without these comments. Raises PatchError if the code would change."""
    if not comments:
        return text
    result = text
    dropped: set[int] = set()
    for comment in sorted(comments, key=lambda c: c.start, reverse=True):
        begin = result.rfind("\n", 0, comment.start) + 1
        end = result.find("\n", comment.end)
        end = len(result) if end < 0 else end
        head, tail = result[begin : comment.start], result[comment.end : end]
        if not head.strip() and not tail.strip():
            # keep an empty line in place, so line numbers stay valid until the end
            size = result.count("\n", begin, end)
            dropped.update(range(comment.line - 1, comment.line + size))
            result = result[:begin] + "\n" * size + result[end:]
        elif not tail.strip():
            size = result.count("\n", comment.start, comment.end)
            dropped.update(range(comment.line, comment.line + size))
            result = result[:begin] + head.rstrip() + "\n" * size + result[end:]
        else:
            size = result.count("\n", comment.start, comment.end)
            dropped.update(range(comment.line, comment.line + size))
            if not head.strip():
                middle, rest = head, tail.lstrip()
            else:
                spaced = head[-1:].isspace() or tail[:1].isspace()
                joined = not spaced and re.match(r"\w", head[-1:]) and re.match(r"\w", tail[:1])
                middle = head.rstrip() if spaced else head
                rest = tail.lstrip() if spaced else tail
                if joined or (spaced and re.match(r"[^,;)\]]", rest)):
                    middle += " "
            result = result[:begin] + middle + rest + "\n" * size + result[end:]
    lines = result.split("\n")
    added = {n for _, _, start, end in line_changes(before, text) for n in range(start, end)}
    kept: list[str] = []
    after_gap = False
    for number, line in enumerate(lines):
        if number in dropped and not line.strip():
            after_gap = True
            continue
        if after_gap and not line.strip() and number in added:
            # the comment stood between two empty lines, one of them is enough
            if not kept or not kept[-1].strip() or number == len(lines) - 2:
                continue
        after_gap = after_gap and not line.strip()
        kept.append(line)
    result = "\n".join(kept)
    # the line end in front of a comment at the very end belongs to the code
    ended = text.endswith("\n") or len(lines) - 1 in dropped
    if result and ended and not result.endswith("\n"):
        result += "\n"
    if not _same_code(path, text, result):
        raise PatchError(
            f"The comments in {PurePosixPath(path).name} could not be removed without changing code."
        )
    return result


def _code_only(path: str, text: str) -> str | None:
    spans = comment_spans(path, text)
    if spans is None:
        return None
    parts, position = [], 0
    for begin, end in spans:
        parts.append(text[position:begin])
        position = end
    parts.append(text[position:])
    code = re.sub(r"\s+", " ", " ".join(parts))
    # spaces only matter between two words
    return re.sub(r"(?<=\W) | (?=\W)", "", code).strip()


def _same_code(path: str, before: str, after: str) -> bool:
    old, new = _code_only(path, before), _code_only(path, after)
    if old is None or old != new:
        return False
    if family(path) == "python":
        try:
            tree = ast.parse(before)
        except (SyntaxError, ValueError, RecursionError):
            return True
        try:
            return ast.dump(tree) == ast.dump(ast.parse(after))
        except (SyntaxError, ValueError, RecursionError):
            return False
    if family(path):
        first, second = CodeFile(path, before).code, CodeFile(path, after).code
        return "".join(first.split()) == "".join(second.split())
    return True


def find(review) -> list[FileComments]:
    """The new comments of every file in a review that can be edited."""
    found = []
    for index, change in enumerate(review.patch.files):
        cancel.check()
        if edit_blocker(change):
            continue
        before, after = review.pair(index)
        try:
            source = editable(after.content)
            old = editable(before.content).text if before.content is not None else ""
        except PatchError:
            continue
        comments = new_comments(change.path, old, source.text)
        if comments:
            found.append(FileComments(index, change.path, source, comments))
    return found


def _removable(path: str, before: str, text: str, comments: tuple) -> tuple:
    """The comments that can go without touching the code. Usually all of them."""
    try:
        without(path, before, text, comments)
        return comments
    except PatchError:
        cancel.check()
        if len(comments) == 1:
            return ()
    middle = len(comments) // 2
    return _removable(path, before, text, comments[:middle]) + _removable(
        path, before, text, comments[middle:]
    )


def cleaned(review, chosen: dict[int, tuple[NewComment, ...]], found) -> tuple[dict, int]:
    """New contents by index in the patch, and how many comments had to stay."""
    result, kept = {}, 0
    for item in found:
        comments = tuple(chosen.get(item.index, ()))
        if not comments:
            continue
        cancel.check()
        before = review.pair(item.index)[0].content
        old = editable(before).text if before is not None else ""
        allowed = _removable(item.path, old, item.source.text, comments)
        kept += len(comments) - len(allowed)
        if allowed:
            text = without(item.path, old, item.source.text, allowed)
            result[item.index] = item.source.encode(text)
    return result, kept
