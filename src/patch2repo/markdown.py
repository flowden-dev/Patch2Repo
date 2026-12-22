"""Markdown as aligned, formatted blocks. Display only: file text is never converted or written here.

Every source line that is not blank belongs to exactly one block, so a change can never be hidden
by formatting. A change that looks the same when formatted is shown as source text instead.
"""

from __future__ import annotations

import difflib
import html
import posixpath
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import PurePosixPath
from urllib.parse import unquote

from markdown_it import MarkdownIt

from .diff import (
    MAX_TEXT_BYTES,
    Rendered,
    decode,
    display_text,
    spans_for_language,
    utf16_length,
)
from .engine import MAX_PREVIEW_IMAGE, FileState
from .theme import C

SUFFIXES = (".md", ".markdown", ".mdown", ".mkd")
RASTER_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".bmp")
MAX_MARKDOWN_BYTES = 512 * 1024
MAX_MARKDOWN_LINES = 6000
MAX_IMAGES = 40
MAX_PAIRED_BLOCKS = 40
SIMILAR = 0.45

ImageLoader = Callable[[str, bool], bytes | None]


@dataclass(frozen=True)
class Block:
    """One paragraph, heading, list item, table or code block. Lines are zero-based."""

    start: int
    end: int
    source: str
    html: str
    kind: str
    look: str
    targets: tuple[str, ...] = ()


@dataclass(frozen=True)
class Row:
    kind: str
    left: Block | None
    right: Block | None
    left_html: str = ""
    right_html: str = ""


@dataclass(frozen=True)
class Formatted:
    rows: tuple[Row, ...]
    changes: tuple[tuple[int, int], ...]
    note: str = ""
    images: dict[str, bytes] = field(default_factory=dict, compare=False)
    single: bool = False


def is_markdown(path: str) -> bool:
    return PurePosixPath(path).suffix.casefold() in SUFFIXES


def _code_html(text: str, language: str = "") -> str:
    lines = []
    for line, spans in zip(text.split("\n"), spans_for_language(text, language), strict=False):
        raw = line.encode("utf-16-le")
        out, position = [], 0
        for span in spans:
            start, end = span.start * 2, (span.start + span.length) * 2
            out.append(html.escape(raw[position:start].decode("utf-16-le")))
            piece = html.escape(raw[start:end].decode("utf-16-le"))
            style = f"color:{span.color}"
            if span.bold:
                style += ";font-weight:600"
            if span.italic:
                style += ";font-style:italic"
            out.append(f'<span style="{style}">{piece}</span>')
            position = end
        out.append(html.escape(raw[position:].decode("utf-16-le")))
        lines.append("".join(out))
    return (
        f'<table width="100%" cellspacing="0" cellpadding="8" bgcolor="{C.RAISED}"><tr><td>'
        f'<pre class="code">{"<br>".join(lines)}</pre></td></tr></table>'
    )


def source_html(text: str) -> str:
    return f'<pre class="source">{html.escape(text)}</pre>'


SIMPLE_TAGS = {
    "p": "p",
    "div": "div",
    "center": "div",
    "strong": "b",
    "b": "b",
    "em": "i",
    "i": "i",
    "cite": "i",
    "var": "i",
    "s": "s",
    "del": "s",
    "strike": "s",
    "u": "u",
    "ins": "u",
    "sub": "sub",
    "sup": "sup",
    "small": "small",
    "big": "big",
    "ul": "ul",
    "ol": "ol",
    "li": "li",
    "span": "span",
    "details": "div",
    "summary": "b",
    "dl": "div",
    "dt": "b",
    "dd": "div",
    "tr": "tr",
    "thead": "thead",
    "tbody": "tbody",
    **{f"h{i}": f"h{i}" for i in range(1, 7)},
}
MONO_TAGS = ("code", "tt", "samp", "kbd")
SILENT_TAGS = ("picture", "source", "html", "body")
VOID_TAGS = ("br", "hr", "img", "source", "wbr", "input")
USED_ATTRIBUTES = {"a": ("href",), "img": ("src", "alt", "width"), "ol": ("start",)}
TABLE_PARENTS = {
    "thead": ("table",),
    "tbody": ("table",),
    "tr": ("table", "thead", "tbody"),
    "td": ("tr",),
    "th": ("tr",),
}
TABLE_PARTS = ("table", "blockquote", *TABLE_PARENTS)


class _Cleaner(HTMLParser):
    """Rebuild HTML from a small set of tags, always balanced and without outside resources.

    Tags that are not shown as formatting appear as text, and comments stay visible.
    """

    def __init__(self, document: _Document):
        super().__init__(convert_charrefs=True)
        self.document = document
        self.out: list[str] = []
        self.look: list[str] = []
        self.targets: list[str] = []
        self.stack: list[tuple[str, str]] = []

    def _put(self, text: str):
        self.out.append(text)
        self.look.append(text)

    def _part(self) -> str:
        """The innermost open part of a table; a quote is drawn as a cell of its own."""
        return next((name for name, _ in reversed(self.stack) if name in TABLE_PARTS), "")

    def _enter_cell(self):
        """Content directly inside a table needs a cell, or Qt would build another table."""
        if self._part() in ("table", "thead", "tbody"):
            self._open("tr", "<tr>", "</tr>")
        if self._part() == "tr":
            self._open("td", '<td align="left">', "</td>")

    def _literal(self, text: str):
        self._enter_cell()
        self._put(f'<span class="hidden">{html.escape(text)}</span>')

    def _open(self, tag: str, opening: str, closing: str):
        self._put(opening)
        self.stack.append((tag, closing))

    def handle_starttag(self, tag, attributes):
        values = {name: value or "" for name, value in attributes}
        if tag not in TABLE_PARENTS and tag not in SILENT_TAGS:
            self._enter_cell()
        trusted = self.document.trusted.get(values.get("id", "")) if tag == "x-block" else None
        if trusted is not None:
            self._put(trusted)
            return
        used = USED_ATTRIBUTES.get(tag, ())
        self.targets += [
            f'{name}="{value}"'
            for name, value in values.items()
            if name not in used and name not in ("align", "style")
        ]
        align = values.get("align", "").lower()
        found = re.search(r"text-align:\s*(left|right|center)", values.get("style", ""))
        align = found.group(1) if found else align
        aligned = f' align="{align}"' if align in ("left", "right", "center") else ""
        if tag == "center":
            aligned = ' align="center"'
        if tag == "br":
            self._put("<br>")
        elif tag == "hr":
            self._put(
                f'<table width="100%" cellspacing="0" cellpadding="0"><tr>'
                f'<td bgcolor="{C.LINE_STRONG}" height="2" style="font-size:1pt">&nbsp;</td>'
                "</tr></table>"
            )
        elif tag == "img":
            self._image(values)
        elif tag == "a":
            target = values.get("href", "")
            if target:
                self.targets.append(target)
            self.out.append(f'<a href="{html.escape(target)}">' if target else "<a>")
            self.look.append("<a>")
            self.stack.append((tag, "</a>"))
        elif tag == "table":
            self._open(
                tag,
                '<table class="grid" cellspacing="0" cellpadding="6" border="1">',
                "</table>",
            )
        elif tag in TABLE_PARENTS and self._part() not in TABLE_PARENTS[tag]:
            self._literal(self.get_starttag_text() or f"<{tag}>")
        elif tag in ("td", "th"):
            aligned = aligned or ' align="left"'
            self._open(tag, f"<{tag}{aligned}>", f"</{tag}>")
        elif tag == "blockquote":
            self._open(
                tag,
                '<table width="100%" cellspacing="0" cellpadding="0"><tr>'
                f'<td width="3" bgcolor="{C.SIGNAL_LINE}"></td>'
                '<td class="quote" style="padding-left:12px">',
                "</td></tr></table>",
            )
        elif tag == "pre":
            self._open(tag, '<pre class="source">', "</pre>")
        elif tag in MONO_TAGS:
            self._open(tag, '<span class="code">&nbsp;', "&nbsp;</span>")
        elif tag == "ol":
            start = values.get("start", "")
            number = f' start="{int(start)}"' if start.isdecimal() and len(start) < 10 else ""
            self._open(tag, f"<ol{number}>", "</ol>")
        elif tag in SIMPLE_TAGS:
            name = SIMPLE_TAGS[tag]
            self._open(tag, f"<{name}{aligned}>", f"</{name}>")
        elif tag not in SILENT_TAGS:
            self._literal(self.get_starttag_text() or f"<{tag}>")

    def handle_startendtag(self, tag, attributes):
        self.handle_starttag(tag, attributes)
        if tag not in VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag == "x-block":
            return
        if not any(name == tag for name, _ in self.stack):
            if tag not in SIMPLE_TAGS and tag not in SILENT_TAGS and tag not in VOID_TAGS:
                self._literal(f"</{tag}>")
            return
        while self.stack:
            name, closing = self.stack.pop()
            self._put(closing)
            if name == tag:
                break

    def handle_data(self, data):
        if data.strip():
            self._enter_cell()
        self._put(html.escape(data))

    def handle_comment(self, data):
        self._literal(f"<!--{data}-->")

    def handle_decl(self, decl):
        self._literal(f"<!{decl}>")

    def handle_pi(self, data):
        self._literal(f"<?{data}>")

    def unknown_decl(self, data):
        self._literal(f"<![{data}]>")

    def _image(self, values: dict[str, str]):
        source, alt = values.get("src", ""), values.get("alt", "")
        key = self.document.image(source)
        if key:
            width = values.get("width", "")
            size = f' width="{int(width)}"' if width.isdecimal() and len(width) < 6 else ""
            self.out.append(f'<img src="{key}"{size} alt="{html.escape(alt)}">')
            self.look.append(html.escape(f"{source} {alt}{size}"))
        else:
            self._literal(f"[image: {alt or source}]")
            self.look.append(html.escape(source))
            self.targets.append(source)

    def finish(self) -> tuple[str, str, tuple[str, ...]]:
        self.close()
        while self.stack:
            self._put(self.stack.pop()[1])
        return "".join(self.out), "".join(self.look), tuple(self.targets)


def _parser() -> MarkdownIt:
    parser = MarkdownIt("commonmark", {"html": True})
    return parser.enable(["table", "strikethrough"])


class _Document:
    """Splits one side of a comparison into blocks."""

    def __init__(self, text: str, folder: str, loader: ImageLoader | None, after: bool):
        self.text = text
        self.lines = text.split("\n")
        self.folder = folder
        self.loader = loader
        self.after = after
        self.images: dict[str, bytes] = {}
        self.keys: dict[str, str] = {}
        self.trusted: dict[str, str] = {}
        self.parser = _parser()
        self.parser.renderer.rules["fence"] = self._fence
        self.parser.renderer.rules["code_block"] = self._fence

    def _fence(self, tokens, index, options, env) -> str:
        token = tokens[index]
        words = token.info.strip().split()
        key = f"{id(self)}-{len(self.trusted)}"
        self.trusted[key] = _code_html(token.content.removesuffix("\n"), words[0] if words else "")
        return f'<x-block id="{key}"></x-block>'

    def image(self, source: str) -> str:
        """A key for an image inside the repository, or nothing for anything else."""
        if source in self.keys:
            return self.keys[source]
        path = unquote(source.split("#")[0].split("?")[0])
        key = ""
        if (
            self.loader
            and path
            and len(self.images) < MAX_IMAGES
            and "\\" not in path
            and not re.match(r"[A-Za-z][A-Za-z0-9+.-]*:|//", path)
        ):
            root = path.startswith("/")
            path = posixpath.normpath(path.lstrip("/") if root else f"{self.folder}/{path}")
            path = path.lstrip("/")
            inside = not path.startswith("..")
            raster = PurePosixPath(path).suffix.casefold() in RASTER_SUFFIXES
            data = self.loader(path, self.after) if inside and raster else None
            if data and len(data) <= MAX_PREVIEW_IMAGE:
                key = f"image:{'after' if self.after else 'before'}:{len(self.images)}"
                self.images[key] = data
        self.keys[source] = key
        return key

    def _block(self, start: int, end: int, markup: str, kind: str) -> Block:
        while end > start + 1 and not self.lines[end - 1].strip():
            end -= 1
        cleaner = _Cleaner(self)
        cleaner.feed(markup)
        shown, look, targets = cleaner.finish()
        # numbering of prepared code blocks must not make equal blocks look different
        return Block(start, end, "\n".join(self.lines[start:end]), shown, kind, look, targets)

    def _loose(self, start: int, end: int, kind: str = "source") -> Block:
        """Lines without a visible form, such as link definitions."""
        text = "\n".join(self.lines[start:end])
        shown = f'<span class="hidden">{source_html(text)}</span>'
        return Block(start, end, text, shown, kind, shown)

    def _front_matter(self) -> int:
        if self.lines and self.lines[0].rstrip() == "---":
            for i in range(1, min(len(self.lines), 200)):
                if self.lines[i].rstrip() in ("---", "..."):
                    return i + 1
        return 0

    def blocks(self) -> list[Block]:
        found: list[Block] = []
        offset = self._front_matter()
        if offset:
            text = "\n".join(self.lines[:offset])
            shown = _code_html(text, "yaml")
            found.append(Block(0, offset, text, shown, "front matter", shown))
        env: dict = {}
        tokens = self.parser.parse("\n".join(self.lines[offset:]), env)
        index = 0
        while index < len(tokens):
            end = index
            depth = 0
            while True:
                depth += tokens[end].nesting
                end += 1
                if depth <= 0:
                    break
            group = tokens[index:end]
            if group[0].type in ("bullet_list_open", "ordered_list_open"):
                self._list(group, env, offset, found)
            else:
                start, stop = group[0].map or (0, 0)
                markup = self.parser.renderer.render(group, self.parser.options, env)
                kind = group[0].tag if group[0].type == "heading_open" else group[0].type
                found.append(self._block(start + offset, stop + offset, markup, kind))
            index = end
        return self._cover(found)

    def _list(self, group, env, offset: int, found: list[Block]):
        """One block per item, so a change marks the item and not the whole list."""
        opening = group[0]
        number = opening.attrGet("start") or 1
        index = 1
        while index < len(group) - 1:
            end = index
            depth = 0
            while True:
                depth += group[end].nesting
                end += 1
                if depth <= 0:
                    break
            item = group[index:end]
            for token in item:
                if token.type == "inline":
                    self._task(token)
                    break
            markup = self.parser.renderer.render(item, self.parser.options, env)
            if opening.type == "ordered_list_open":
                markup = f'<ol start="{number}">{markup}</ol>'
                number = int(number) + 1
            else:
                markup = f"<ul>{markup}</ul>"
            start, stop = item[0].map
            found.append(self._block(start + offset, stop + offset, markup, "item"))
            index = end

    @staticmethod
    def _task(token):
        first = token.children[0] if token.children else None
        if first is not None and first.type == "text":
            box = re.match(r"\[([ xX])\] ", first.content)
            if box:
                mark = "☐ " if box.group(1) == " " else "☑ "
                first.content = mark + first.content[box.end() :]

    def _cover(self, found: list[Block]) -> list[Block]:
        """Add a source block for every line that no parsed block covers."""
        result: list[Block] = []
        position = 0
        for block in [*sorted(found, key=lambda b: b.start), None]:
            stop = block.start if block else len(self.lines)
            start = None
            for i in range(position, stop + 1):
                filled = i < stop and bool(self.lines[i].strip())
                if filled and start is None:
                    start = i
                elif not filled and start is not None:
                    result.append(self._loose(start, i))
                    start = None
            if block:
                result.append(block)
                position = max(position, block.end)
        return result


def _pair(old: list[Block], new: list[Block]) -> list[tuple[Block | None, Block | None]]:
    """Match rewritten blocks with their closest counterpart and keep the order."""
    if not old or not new:
        return [(b, None) for b in old] + [(None, b) for b in new]
    if max(len(old), len(new)) > MAX_PAIRED_BLOCKS:
        size = max(len(old), len(new))
        return [
            (old[i] if i < len(old) else None, new[i] if i < len(new) else None)
            for i in range(size)
        ]
    if len(old) == len(new) == 1:
        return [(old[0], new[0])]
    score = [[0.0] * (len(new) + 1) for _ in range(len(old) + 1)]
    alike = [[0.0] * len(new) for _ in old]
    for i in range(len(old) - 1, -1, -1):
        for k in range(len(new) - 1, -1, -1):
            matcher = difflib.SequenceMatcher(None, old[i].source[:2000], new[k].source[:2000])
            value = 0.0
            if old[i].kind == new[k].kind and matcher.quick_ratio() >= SIMILAR:
                ratio = matcher.ratio()
                value = ratio if ratio >= SIMILAR else 0.0
            alike[i][k] = value
            score[i][k] = max(
                score[i + 1][k], score[i][k + 1], value and value + score[i + 1][k + 1]
            )
    pairs: list[tuple[Block | None, Block | None]] = []
    i = k = 0
    while i < len(old) and k < len(new):
        if alike[i][k] and score[i][k] == alike[i][k] + score[i + 1][k + 1]:
            pairs.append((old[i], new[k]))
            i, k = i + 1, k + 1
        elif score[i][k] == score[i + 1][k]:
            pairs.append((old[i], None))
            i += 1
        else:
            pairs.append((None, new[k]))
            k += 1
    pairs += [(b, None) for b in old[i:]] + [(None, b) for b in new[k:]]
    # a removed block directly before an added one of the same kind is a rewrite
    merged: list[tuple[Block | None, Block | None]] = []
    for left, right in pairs:
        previous = merged[-1] if merged else (None, None)
        if left is None and previous[1] is None and previous[0] is not None:
            if previous[0].kind == right.kind:
                merged[-1] = (previous[0], right)
                continue
        merged.append((left, right))
    return merged


def _extra(block: Block, other: Block) -> str:
    """Link targets and attributes that changed without being visible in the text."""
    changed = [t for t in dict.fromkeys(block.targets) if t not in other.targets]
    return "".join(f'<p class="target">→ {html.escape(t)}</p>' for t in changed)


def _row(left: Block | None, right: Block | None) -> Row:
    if left is None:
        return Row("added", None, right, "", right.html)
    if right is None:
        return Row("removed", left, None, left.html, "")
    if left.source == right.source:
        return Row("equal", left, right, left.html, right.html)
    if left.look == right.look and left.targets == right.targets:
        return Row("changed", left, right, source_html(left.source), source_html(right.source))
    return Row(
        "changed", left, right, left.html + _extra(left, right), right.html + _extra(right, left)
    )


def _changes(rows: list[Row]) -> tuple[tuple[int, int], ...]:
    """Runs of changed rows. A heading starts a new one, so a rewrite is read section by section."""
    found: list[tuple[int, int]] = []
    start = None
    for i, row in enumerate([*rows, None]):
        changed = row is not None and row.kind != "equal"
        heading = changed and any(
            b is not None and re.fullmatch(r"h[1-6]", b.kind) for b in (row.left, row.right)
        )
        if start is not None and (not changed or heading):
            found.append((start, i))
            start = None
        if changed and start is None:
            start = i
    return tuple(found)


def _only_blank(raw: Rendered, start: int) -> bool:
    for old, new in zip(raw.left[start:], raw.right[start:], strict=False):
        if old.kind == "equal":
            return True
        if old.text.strip() or new.text.strip():
            return False
    return True


def _text(state: FileState, encoding: str) -> str | None:
    if state.content is None:
        return None
    if len(state.content) > min(MAX_MARKDOWN_BYTES, MAX_TEXT_BYTES) or b"\0" in state.content:
        raise ValueError("too large")
    text = display_text(decode(state.content, encoding)[0].replace("\r\n", "\n"))
    text = text.removesuffix("\n")
    if text.count("\n") >= MAX_MARKDOWN_LINES:
        raise ValueError("too large")
    return text


def _folder(path: str) -> str:
    folder = str(PurePosixPath(path).parent)
    return "" if folder == "." else folder


def compare(
    before: FileState,
    after: FileState,
    raw: Rendered,
    encoding: str = "Auto",
    loader: ImageLoader | None = None,
) -> Formatted | None:
    """The formatted comparison, or None when the file should be read as plain text."""
    if raw.limited:
        return None
    try:
        old, new = _text(before, encoding), _text(after, encoding)
    except ValueError:
        return None
    documents = [
        _Document(text or "", _folder(state.path), loader, side)
        for text, state, side in ((old, before, False), (new, after, True))
    ]
    left, right = (document.blocks() for document in documents)
    rows: list[Row] = []
    matcher = difflib.SequenceMatcher(
        None, [(b.kind, b.source) for b in left], [(b.kind, b.source) for b in right], False
    )
    for tag, i, j, k, n in matcher.get_opcodes():
        if tag == "equal":
            rows += [_row(a, b) for a, b in zip(left[i:j], right[k:n], strict=True)]
        else:
            rows += [_row(a, b) for a, b in _pair(left[i:j], right[k:n])]
    note = raw.note
    if any(_only_blank(raw, start) for start in raw.changes):
        note += " · Some changes only add or remove blank lines. They show in the raw text"
    images = {**documents[0].images, **documents[1].images}
    return Formatted(tuple(rows), _changes(rows), note, images, old is None or new is None)


def preview(text: str, path: str, loader: ImageLoader | None = None) -> Formatted | None:
    """One formatted side for the editor."""
    if len(text) > MAX_MARKDOWN_BYTES or text.count("\n") >= MAX_MARKDOWN_LINES:
        return None
    document = _Document(display_text(text), _folder(path), loader, True)
    rows = tuple(Row("equal", None, block, "", block.html) for block in document.blocks())
    return Formatted(rows, (), "", document.images, True)


def changed_words(old: str, new: str) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """Changed ranges in UTF-16 units, compared word by word so prose stays readable.

    A mostly rewritten sentence gets none: the color of the block already says it changed.
    """
    a, b = (re.findall(r"\s+|\w+|[^\w\s]", text) for text in (old, new))
    matcher = difflib.SequenceMatcher(None, a, b, False)
    if max(len(a), len(b)) > 12 and matcher.ratio() < 0.6:
        return [], []

    def ranges(words, spans):
        starts = [0]
        for word in words:
            starts.append(starts[-1] + utf16_length(word))
        merged: list[list[int]] = []
        for i, j in spans:
            if i == j:
                continue
            if merged and not "".join(words[merged[-1][1] : i]).strip():
                merged[-1][1] = j
            else:
                merged.append([i, j])
        return [(starts[i], starts[j] - starts[i]) for i, j in merged]

    codes = [code for code in matcher.get_opcodes() if code[0] != "equal"]
    return ranges(a, [c[1:3] for c in codes]), ranges(b, [c[3:5] for c in codes])
