"""The comparison of one file, ready to be shown. Also runs in a helper process, so no Qt here."""

from __future__ import annotations

import logging
import marshal
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath

from .diff import MAX_SYNTAX_BYTES, Line, Rendered, render
from .engine import FileState, repository_image
from .markdown import compare, is_markdown
from .symbols import family, outline

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".svg", ".webp", ".ico")
PACKED_LINES = 1000


@dataclass(frozen=True)
class Comparison:
    before: FileState
    after: FileState
    path: str
    encoding: str = "Auto"
    # for the pictures in Markdown: the repository, and the files of the patch by side
    root: Path | None = None
    pictures: dict[bool, dict[str, bytes | None]] = field(default_factory=dict)

    @classmethod
    def of(cls, review, index: int, encoding: str) -> Comparison:
        before, after = review.pair(index)
        path = review.patch.files[index].path
        if not is_markdown(path):
            return cls(before, after, path, encoding)
        pictures = {
            side: {
                state.path: state.content
                if PurePosixPath(state.path).suffix.casefold() in IMAGE_SUFFIXES
                else None
                for state in states
            }
            for side, states in ((True, review.after), (False, review.before))
        }
        return cls(before, after, path, encoding, review.repo.root, pictures)

    def picture(self, path: str, after: bool) -> bytes | None:
        """Files of the patch first, then files of the repository."""
        files = self.pictures.get(after, {})
        if path in files or self.root is None:
            return files.get(path)
        return repository_image(self.root, path)


def compared(work: Comparison) -> Rendered:
    rendered = render(work.before, work.after, work.path, work.encoding)
    if not is_markdown(work.path):
        old = work.before.path or work.path
        return replace(rendered, outlines=outlines(rendered, old, work.path))
    try:
        content = compare(work.before, work.after, rendered, work.encoding, work.picture)
    except Exception as exc:
        logging.getLogger("patch2repo").warning("Formatted view of %s: %s", work.path, exc)
        content = None
    return replace(rendered, formatted=content)


def outlines(rendered: Rendered, before: str, after: str) -> tuple[tuple, tuple]:
    """Classes and functions of both sides of a comparison, for the bars above the code."""
    if rendered.limited:
        return (), ()
    try:
        return tuple(
            _outline(lines, path)
            for lines, path in ((rendered.left, before), (rendered.right, after))
        )
    except Exception as exc:
        # the comparison itself matters more than the bar above it
        logging.getLogger("patch2repo").warning("Outline of %s: %s", after, exc)
        return (), ()


def _outline(lines: tuple[Line, ...], path: str) -> tuple:
    text = "\n".join(line.text for line in lines if line.number is not None)
    if not family(path) or len(text) > 4 * MAX_SYNTAX_BYTES:
        return ()
    return outline(text, path)


def pack(rendered: Rendered) -> tuple:
    """Lines as small blocks of plain data. Reading one block is short, so the window can
    take its turn in between."""
    sides = tuple(
        [
            marshal.dumps(
                [
                    (line.text, line.number, line.kind, line.syntax, line.emphasis)
                    for line in lines[start : start + PACKED_LINES]
                ]
            )
            for start in range(0, len(lines), PACKED_LINES)
        ]
        for lines in (rendered.left, rendered.right)
    )
    return sides, replace(rendered, left=(), right=())


def unpack(packed: tuple) -> Rendered:
    sides, rest = packed
    left, right = (
        tuple(Line(*row) for block in blocks for row in marshal.loads(block)) for blocks in sides
    )
    return replace(rest, left=left, right=right)


def packed_comparison(work: Comparison) -> tuple:
    return pack(compared(work))
