"""Reads Markdown comparisons and previews as formatted text, aligned row by row."""

from __future__ import annotations

import dataclasses
import difflib
from bisect import bisect_right

from PySide6.QtCore import QBuffer, QByteArray, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QImage,
    QImageReader,
    QPainter,
    QPen,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextFrameFormat,
    QTextLength,
    QTextTable,
)
from PySide6.QtWidgets import QTextBrowser

from .diff import utf16_length
from .markdown import Formatted, changed_words, source_html
from .overview import ChangeBlock, ChangeOverview, Marker, OverviewData
from .theme import MONO_FAMILY, UI_FAMILY, C

MAX_IMAGE_WIDTH = 1400
PADDING = 16
HEADINGS = ("h1", "h2", "h3", "h4", "h5", "h6")


def _sheet(size: float, mono: str) -> str:
    heading = f"color:{C.TEXT}; font-weight:600; margin-top:0; margin-bottom:4px;"
    return f"""
    p, div {{ margin-top:0; margin-bottom:6px; line-height:128%; }}
    h1 {{ {heading} font-size:{size * 1.75:.1f}pt; }}
    h2 {{ {heading} font-size:{size * 1.4:.1f}pt; }}
    h3 {{ {heading} font-size:{size * 1.18:.1f}pt; }}
    h4, h5, h6 {{ {heading} font-size:{size:.1f}pt; }}
    ul, ol {{ margin-top:0; margin-bottom:0; }}
    li {{ margin-top:0; margin-bottom:3px; line-height:128%; }}
    a {{ color:{C.SIGNAL}; text-decoration:none; }}
    pre {{ font-family:'{mono}'; font-size:{size * 0.92:.1f}pt; margin:0; white-space:pre-wrap; }}
    pre.source {{ color:{C.TEXT}; margin-bottom:6px; }}
    span.code {{ font-family:'{mono}'; font-size:{size * 0.92:.1f}pt; background-color:{C.HOVER}; }}
    .hidden {{ color:{C.DIM}; font-family:'{mono}'; font-size:{size * 0.88:.1f}pt; }}
    .target {{ color:{C.AMBER}; font-family:'{mono}'; font-size:{size * 0.85:.1f}pt; }}
    .quote {{ color:{C.DIM}; }}
    table.grid {{ border-collapse:collapse; border-style:solid; border-color:{C.LINE_STRONG}; margin-bottom:8px; }}
    th {{ font-weight:600; background-color:{C.RAISED}; }}
    """


def decode_images(content: Formatted | None) -> Formatted | None:
    """Turn image bytes into bounded images. Safe to call outside the window's thread."""
    if content is None or not content.images:
        return content
    images = {}
    for key, data in content.images.items():
        buffer = QBuffer()
        buffer.setData(QByteArray(data))
        reader = QImageReader(buffer)
        size = reader.size()
        if size.isValid() and size.width() > MAX_IMAGE_WIDTH:
            height = max(1, size.height() * MAX_IMAGE_WIDTH // size.width())
            reader.setScaledSize(QSize(MAX_IMAGE_WIDTH, height))
        images[key] = reader.read()
    return dataclasses.replace(content, images=images)


class FormattedView(QTextBrowser):
    """One table with a row per block. Two columns compare, a single column previews."""

    line_clicked = Signal(int)
    change_requested = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("formatted")
        self.setFrameShape(QTextBrowser.Shape.NoFrame)
        self.setOpenLinks(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.overview = ChangeOverview(self)
        self.setVerticalScrollBar(self.overview)
        self.overview.row_requested.connect(self._overview_jump)
        self.content = Formatted((), ())
        self.active = -1
        self.points = 11.0
        self.mono = MONO_FAMILY
        self._table: QTextTable | None = None
        self._tops: list[float] | None = None
        self._leads: list[int] = []
        self._images: list[tuple[int, int]] = []
        self._decoded: dict[str, QImage] = {}
        self._width = 0
        self.highlighted.connect(lambda url: self.setToolTip(url.toString()))
        self._refresh = QTimer(self)
        self._refresh.setSingleShot(True)
        self._refresh.setInterval(0)
        self._refresh.timeout.connect(self._update_overview)

    # content

    def set_code_font(self, size: float, family: str | None = None):
        if (size, family or self.mono) == (self.points, self.mono):
            return
        self.points, self.mono = float(size), family or self.mono
        if self.content.rows:
            self.show_content(self.content)

    def show_content(self, content: Formatted, keep_position: bool = False):
        position = self.verticalScrollBar().value()
        self.content = content
        self.active = -1
        self._table = None
        self._tops = None
        self._images = []
        self._decoded = {}
        document = QTextDocument(self)
        font = QFont(UI_FAMILY)
        font.setPointSizeF(self.points)
        document.setDefaultFont(font)
        document.setDefaultStyleSheet(_sheet(self.points, self.mono))
        document.setDocumentMargin(0)
        document.setIndentWidth(24)
        for key, image in content.images.items():
            self._decoded[key] = image
            document.addResource(QTextDocument.ResourceType.ImageResource, key, image)
        if content.rows:
            cells = [(row.left_html, row.right_html) for row in content.rows]
            self._table = self._fill(document, cells)
            if self._table is None:
                cells = [
                    tuple(source_html(b.source) if b else "" for b in (row.left, row.right))
                    for row in content.rows
                ]
                self._table = self._fill(document, cells)
            self._style(document)
        self.setDocument(document)
        self._width = 0
        self._fit_images()
        document.documentLayout().documentSizeChanged.connect(self._layout_changed)
        self._layout_changed()
        if keep_position:
            self.verticalScrollBar().setValue(position)

    def _fill(self, document: QTextDocument, cells: list[tuple[str, str]]) -> QTextTable | None:
        """Build the table, or return nothing when markup broke its rows apart."""
        single = self.content.single
        body = "".join(
            f"<tr><td>{right or left}</td></tr>"
            if single
            else f"<tr><td>{left}</td><td>{right}</td></tr>"
            for left, right in cells
        )
        document.setHtml(f'<table width="100%" cellspacing="0" cellpadding="0">{body}</table>')
        frames = document.rootFrame().childFrames()
        if len(frames) != 1 or not isinstance(frames[0], QTextTable):
            return None
        table = frames[0]
        fits = (table.rows(), table.columns()) == (len(cells), 1 if single else 2)
        return table if fits else None

    def _style(self, document: QTextDocument):
        table = self._table
        if table is None:
            return
        columns = table.columns()
        layout = table.format()
        layout.setBorder(0)
        layout.setColumnWidthConstraints(
            [QTextLength(QTextLength.Type.PercentageLength, 100 / columns)] * columns
        )
        table.setFormat(layout)
        colors = {"removed": C.REMOVED_SOFT, "added": C.ADDED_SOFT}
        self._leads = []
        for i, row in enumerate(self.content.rows):
            heading = any(b is not None and b.kind in HEADINGS for b in (row.left, row.right))
            item = all(b is None or b.kind == "item" for b in (row.left, row.right))
            lead = 14 if i == 0 or heading else 1 if item else 4
            self._leads.append(lead)
            for column in range(columns):
                cell = table.cellAt(i, column)
                fmt = cell.format().toTableCellFormat()
                fmt.setLeftPadding(PADDING + 4)
                fmt.setRightPadding(PADDING)
                fmt.setTopPadding(lead)
                fmt.setBottomPadding(1 if item else 3)
                if row.kind != "equal" and not self.content.single:
                    side = "removed" if column == 0 else "added"
                    if (row.left if column == 0 else row.right) is None:
                        fmt.setBackground(QBrush(QColor(C.GAP), Qt.BrushStyle.BDiagPattern))
                    else:
                        fmt.setBackground(QColor(colors[side]))
                cell.setFormat(fmt)
            if row.kind == "changed" and columns == 2:
                self._emphasize(document, table.cellAt(i, 0), table.cellAt(i, 1))
        frames = list(table.childFrames())
        while frames:
            frame = frames.pop()
            frames += frame.childFrames()
            if isinstance(frame, QTextTable) and frame.format().border():
                grid = frame.format()
                grid.setBorder(1)
                grid.setBorderCollapse(True)
                grid.setBorderStyle(QTextFrameFormat.BorderStyle.BorderStyle_Solid)
                grid.setBorderBrush(QColor(C.LINE_STRONG))
                frame.setFormat(grid)
                for index in range(frame.rows() * frame.columns()):
                    cell = frame.cellAt(*divmod(index, frame.columns()))
                    edge = cell.format().toTableCellFormat()
                    edge.setBorder(1)
                    edge.setBorderStyle(QTextFrameFormat.BorderStyle.BorderStyle_Solid)
                    edge.setBorderBrush(QColor(C.LINE_STRONG))
                    cell.setFormat(edge)
        block = document.begin()
        while block.isValid():
            first = len(self._images)
            fragments = block.begin()
            while not fragments.atEnd():
                fragment = fragments.fragment()
                if fragment.charFormat().isImageFormat():
                    self._images += [(fragment.position() + k, 0) for k in range(fragment.length())]
                fragments += 1
            if len(self._images) > first:
                # a proportional line height would also stretch the image line
                fmt = block.blockFormat()
                fmt.setLineHeight(0, QTextBlockFormat.LineHeightTypes.SingleHeight.value)
                QTextCursor(block).setBlockFormat(fmt)
            block = block.next()

    @staticmethod
    def _segments(document: QTextDocument, cell) -> list[tuple[int, str]]:
        found = []
        block = document.findBlock(cell.firstPosition())
        while block.isValid() and block.position() <= cell.lastPosition():
            position = block.position()
            for text in block.text().split("\u2028"):
                if text.strip():
                    found.append((position, text))
                position += utf16_length(text) + 1
            block = block.next()
        return found

    def _emphasize(self, document: QTextDocument, left, right):
        """Brighten the words that differ between two versions of a block."""
        old, new = self._segments(document, left), self._segments(document, right)
        matcher = difflib.SequenceMatcher(None, [t for _, t in old], [t for _, t in new], False)
        for tag, i, j, k, n in matcher.get_opcodes():
            if tag == "equal":
                continue
            for offset in range(max(j - i, n - k)):
                a = old[i + offset] if i + offset < j else None
                b = new[k + offset] if k + offset < n else None
                if a and b:
                    before, after = changed_words(a[1], b[1])
                else:
                    before = [(0, utf16_length(a[1]))] if a else []
                    after = [(0, utf16_length(b[1]))] if b else []
                for segment, ranges, color in (
                    (a, before, C.REMOVED_STRONG),
                    (b, after, C.ADDED_STRONG),
                ):
                    for start, length in ranges:
                        cursor = QTextCursor(document)
                        cursor.setPosition(segment[0] + start)
                        cursor.setPosition(
                            segment[0] + start + length, QTextCursor.MoveMode.KeepAnchor
                        )
                        fmt = QTextCharFormat()
                        fmt.setBackground(QColor(color))
                        cursor.mergeCharFormat(fmt)

    def _fit_images(self):
        columns = self._table.columns() if self._table else 1
        room = self.viewport().width() // columns - 2 * PADDING - 8
        if room == self._width or room < 40:
            return
        self._width = room
        fitted = []
        for position, wanted in self._images:
            cursor = QTextCursor(self.document())
            cursor.setPosition(position)
            cursor.setPosition(position + 1, QTextCursor.MoveMode.KeepAnchor)
            fmt = cursor.charFormat().toImageFormat()
            image = self._decoded.get(fmt.name())
            if image is None or image.isNull():
                fitted.append((position, wanted))
                continue
            wanted = wanted or int(fmt.width()) or image.width()
            width = min(wanted, room)
            fmt.setWidth(width)
            fmt.setHeight(max(1, width * image.height() / max(1, image.width())))
            cursor.setCharFormat(fmt)
            fitted.append((position, wanted))
        self._images = fitted

    # geometry

    def _layout_changed(self, *_):
        self._tops = None
        self._refresh.start()

    def tops(self) -> list[float]:
        """The top of every row, followed by the bottom of the last one."""
        if self._tops is None:
            if self._table is None:
                self._tops = [0.0]
                return self._tops
            layout = self.document().documentLayout()
            tops = []
            for i in range(self._table.rows()):
                edges = []
                for column in range(self._table.columns()):
                    cell = self._table.cellAt(i, column)
                    block = cell.firstCursorPosition().block()
                    edges.append(layout.blockBoundingRect(block).top())
                tops.append(max(0.0, min(edges) - self._leads[i]))
            tops.append(layout.frameBoundingRect(self._table).bottom())
            self._tops = tops
        return self._tops

    def _update_overview(self):
        tops = self.tops()
        height = int(self.document().size().height())
        markers, blocks = [], []
        for start, end in self.content.changes:
            removed = added = 0
            for i in range(start, end):
                row = self.content.rows[i]
                top, bottom = int(tops[i]), max(int(tops[i]) + 1, int(tops[i + 1]))
                if row.left and row.kind != "equal":
                    markers.append(Marker(top, bottom, "removed"))
                    removed += row.left.end - row.left.start
                if row.right and row.kind != "equal":
                    markers.append(Marker(top, bottom, "added"))
                    added += row.right.end - row.right.start
            blocks.append(ChangeBlock(int(tops[start]), int(tops[end]), removed, added))
        self.overview.set_data(OverviewData(max(height, 1), tuple(markers), tuple(blocks)))
        self.viewport().update()

    def overview_row(self) -> int:
        if 0 <= self.active < len(self.content.changes):
            return int(self.tops()[self.content.changes[self.active][0]])
        return self.verticalScrollBar().value()

    def _overview_jump(self, y: int):
        tops = self.tops()
        for index, (start, end) in enumerate(self.content.changes):
            if int(tops[start]) <= y < int(tops[end]):
                self.change_requested.emit(index)
                return
        self.verticalScrollBar().setValue(y - self.viewport().height() // 2)

    def row_at(self, y: float) -> int:
        """The row at a viewport position."""
        rows = bisect_right(self.tops(), y + self.verticalScrollBar().value()) - 1
        return max(0, min(rows, len(self.content.rows) - 1))

    # navigation

    def goto_change(self, index: int):
        self.active = index
        if 0 <= index < len(self.content.changes):
            start, end = self.content.changes[index]
            tops = self.tops()
            room = self.viewport().height()
            size = tops[end] - tops[start]
            lead = max(24.0, min((room - size) / 2, room / 3))
            self.verticalScrollBar().setValue(int(tops[start] - lead))
        self.viewport().update()

    def line_number(self, after: bool) -> int:
        """The source line of the active change, or of the first visible block."""
        if not self.content.rows:
            return 1
        if 0 <= self.active < len(self.content.changes):
            first = self.content.changes[self.active][0]
        else:
            first = self.row_at(4)
        for i in (*range(first, len(self.content.rows)), *range(first - 1, -1, -1)):
            row = self.content.rows[i]
            block = row.right if after else row.left
            if block is not None:
                return block.start + 1
        return 1

    def show_line(self, line: int):
        """Keep the block of a source line in view while the editor moves."""
        found = -1
        for i, row in enumerate(self.content.rows):
            if row.right is not None and row.right.start < line:
                found = i
        if found < 0:
            self.verticalScrollBar().setValue(0)
            return
        tops = self.tops()
        bar = self.verticalScrollBar()
        room = self.viewport().height()
        if tops[found] < bar.value() or min(tops[found + 1], tops[found] + 60) > bar.value() + room:
            bar.setValue(int(tops[found] - room / 3))

    # events

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_images()
        self._layout_changed()

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton and not self.textCursor().hasSelection():
            if self.content.rows:
                block = self.content.rows[self.row_at(event.position().y())].right
                if block is not None:
                    self.line_clicked.emit(block.start + 1)

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.content.rows or self._table is None:
            return
        painter = QPainter(self.viewport())
        offset = self.verticalScrollBar().value()
        tops = self.tops()
        width, height = self.viewport().width(), self.viewport().height()
        middle = width // 2
        if not self.content.single:
            painter.fillRect(middle, 0, 1, height, QColor(C.LINE))
        first = self.row_at(0)
        for i in range(first, len(self.content.rows)):
            top = tops[i] - offset
            if top > height:
                break
            row = self.content.rows[i]
            if row.kind == "equal":
                continue
            bar = QRectF(0, top, 3, tops[i + 1] - tops[i])
            if self.content.single:
                painter.fillRect(bar, QColor(C.ADDED if row.right else C.REMOVED))
                continue
            if row.left:
                painter.fillRect(bar, QColor(C.REMOVED))
            if row.right:
                painter.fillRect(bar.translated(middle + 1, 0), QColor(C.ADDED))
        if 0 <= self.active < len(self.content.changes):
            start, end = self.content.changes[self.active]
            frame = QRectF(0.5, tops[start] - offset, width - 1, tops[end] - tops[start] - 1)
            painter.setPen(QPen(QColor(C.SIGNAL), 1))
            painter.drawRect(frame)
