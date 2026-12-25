from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from functools import lru_cache, partial

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QCursor,
    QFont,
    QFontMetrics,
    QPainter,
    QTextCharFormat,
    QTextCursor,
    QTextLayout,
    QTextOption,
)
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .diff import Line, Rendered, character_index, utf16_length
from .formatted import FormattedView
from .overview import OVERVIEW_WIDTH, ChangeOverview, OverviewData
from .symbols import Scope, chain
from .theme import MONO_FAMILY, C

_WORD = re.compile(r"\$?\w+")
SCOPE_ICONS = {
    "namespace": "braces",
    "class": "class",
    "enum": "enum",
    "function": "function",
}


@lru_cache(maxsize=512)
def _look(color: str, bold: bool, italic: bool) -> QTextCharFormat:
    look = QTextCharFormat()
    look.setForeground(QColor(color))
    if bold:
        look.setFontWeight(QFont.Weight.Bold)
    look.setFontItalic(italic)
    return look


class Gutter(QWidget):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self):
        return QSize(self.editor.gutter_width(), 0)

    def paintEvent(self, event):
        self.editor.paint_gutter(event)

    def mouseMoveEvent(self, event):
        self.editor.gutter_moved(event.position().toPoint())

    def leaveEvent(self, event):
        self.editor.gutter_moved(None)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.editor.gutter_pressed(event.position().toPoint())


class CodeEditor(QPlainTextEdit):
    """Code with line numbers. Colors are only worked out for the lines on screen."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lines: tuple[Line, ...] = ()
        self.active = (-1, -1)
        self._words: list[QTextEdit.ExtraSelection] = []
        # one flag per line: its text has its colors
        self._colored = bytearray()
        self._loading = False
        self._fills = {
            "added": (QBrush(QColor(C.ADDED_SOFT)), QBrush(QColor(C.ADDED_STRONG))),
            "removed": (QBrush(QColor(C.REMOVED_SOFT)), QBrush(QColor(C.REMOVED_STRONG))),
            "gap": (QBrush(QColor(C.GAP), Qt.BrushStyle.BDiagPattern), None),
        }
        self.code_family = MONO_FAMILY
        self.setReadOnly(True)
        self.setUndoRedoEnabled(False)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setFrameShape(QPlainTextEdit.Shape.NoFrame)
        self.setTabStopDistance(32)
        self.gutter = Gutter(self)
        self.overview = ChangeOverview(self)
        self.setVerticalScrollBar(self.overview)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.blockCountChanged.connect(self.update_gutter_width)
        self.updateRequest.connect(self.update_gutter)
        self.set_code_font(11)
        self.update_gutter_width()

    def set_code_font(self, size, family: str | None = None):
        if family:
            self.code_family = family
        font = QFont(self.code_family)
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setPointSizeF(size)
        self.setFont(font)
        self.setTabStopDistance(self.fontMetrics().horizontalAdvance(" ") * 4)
        self.update_gutter_width()

    def show_whitespace(self, visible: bool):
        option = self.document().defaultTextOption()
        flags = option.flags()
        if visible:
            flags |= QTextOption.Flag.ShowTabsAndSpaces
        else:
            flags &= ~QTextOption.Flag.ShowTabsAndSpaces
        option.setFlags(flags)
        self.document().setDefaultTextOption(option)
        self.viewport().update()

    def gutter_width(self):
        return 26 + self.fontMetrics().horizontalAdvance("9") * max(3, len(str(len(self.lines))))

    def update_gutter_width(self, *_):
        width = self.gutter_width()
        if not self._loading and self.viewportMargins().left() != width:
            self.setViewportMargins(width, 0, 0, 0)

    def update_gutter(self, rect, dy):
        if self._loading:
            return
        if dy:
            self.gutter.scroll(0, dy)
        else:
            self.gutter.update(0, rect.y(), self.gutter.width(), rect.height())
        if rect.contains(self.viewport().rect()):
            self.update_gutter_width()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        area = self.viewport().geometry()
        self.gutter.setGeometry(QRect(0, area.top(), self.gutter_width(), area.height()))

    def paintEvent(self, event):
        area = event.rect()
        painter = QPainter(self.viewport())
        width, shift = self.viewport().width(), self.contentOffset()
        block = self.firstVisibleBlock()
        top = self.blockBoundingGeometry(block).translated(shift).top()
        while block.isValid() and top <= area.bottom():
            row = block.blockNumber()
            if row >= len(self.lines):
                break
            if not self._colored[row]:
                self._color(block, row)
            height = self.blockBoundingRect(block).height()
            line = self.lines[row]
            fill = self._fills.get(line.kind)
            if fill is not None and top + height >= area.top():
                painter.fillRect(QRectF(0, top, width, height), fill[0])
                if line.emphasis:
                    drawn = block.layout().lineAt(0)
                    for start, length in line.emphasis:
                        left = drawn.cursorToX(start)[0]
                        right = drawn.cursorToX(start + length)[0]
                        painter.fillRect(
                            QRectF(shift.x() + left, top, right - left, height), fill[1]
                        )
            top += height
            block = block.next()
        painter.end()
        super().paintEvent(event)

    def _color(self, block, row: int):
        self._colored[row] = 1
        ranges = []
        for start, length, *look in self.lines[row].syntax:
            part = QTextLayout.FormatRange()
            part.start, part.length, part.format = start, length, _look(*look)
            ranges.append(part)
        layout = block.layout()
        if ranges or layout.formats():
            layout.setFormats(ranges)
            layout.clearLayout()

    def paint_gutter(self, event):
        painter = QPainter(self.gutter)
        painter.fillRect(event.rect(), QColor(C.GUTTER))
        width = self.gutter.width()
        painter.fillRect(width - 1, event.rect().top(), 1, event.rect().height(), QColor(C.LINE))
        block = self.firstVisibleBlock()
        top = round(self.blockBoundingGeometry(block).translated(self.contentOffset()).top())
        start, end = self.active
        while block.isValid() and top <= event.rect().bottom():
            height = round(self.blockBoundingRect(block).height())
            row = block.blockNumber()
            if block.isVisible() and top + height >= event.rect().top() and row < len(self.lines):
                line = self.lines[row]
                active = start <= row < end
                if active:
                    painter.fillRect(0, top, width - 1, height, QColor(C.SIGNAL_SOFT))
                if line.kind in ("added", "removed"):
                    color = C.ADDED if line.kind == "added" else C.REMOVED
                    painter.fillRect(0, top, 3, height, QColor(color))
                if line.number is not None:
                    painter.setPen(QColor(C.SIGNAL if active else C.FAINT))
                    painter.drawText(
                        0, top, width - 10, height, Qt.AlignmentFlag.AlignRight, str(line.number)
                    )
                self.paint_mark(painter, row, top, height)
            top += height
            block = block.next()

    def paint_mark(self, painter, row: int, top: int, height: int):
        """Room for a sign left of the line number."""

    def gutter_moved(self, point):
        pass

    def gutter_pressed(self, point):
        pass

    def word_mark(self, row: int, column: int, length: int, color: str, underline=False):
        """An extra selection for some characters of a line."""
        block = self.document().findBlockByNumber(row)
        selection = QTextEdit.ExtraSelection()
        selection.cursor = QTextCursor(block)
        begin = block.position() + min(column, max(0, block.length() - 1))
        end = block.position() + min(column + length, max(0, block.length() - 1))
        selection.cursor.setPosition(begin)
        selection.cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        if underline:
            selection.format.setForeground(QColor(color))
            selection.format.setFontUnderline(True)
        else:
            selection.format.setBackground(QColor(color))
        return selection

    def show_words(self, words: list):
        if words or self._words:
            self._words = words
            self.setExtraSelections(words)

    def set_active(self, start: int, end: int):
        if (start, end) != self.active:
            self.active = (start, end)
            self.gutter.update()

    def set_lines(self, lines: tuple[Line, ...]):
        self.setUpdatesEnabled(False)
        self._loading = True
        try:
            self.lines = lines
            self.active = (-1, -1)
            self._colored = bytearray(len(lines))
            if self._words:
                self._words = []
                self.setExtraSelections([])
            self.setPlainText("\n".join(line.text for line in lines))
            self._measure()
        finally:
            self._loading = False
            self.update_gutter_width()
            self.setUpdatesEnabled(True)
        self.gutter.update()

    def _measure(self):
        """Lay out the longest line, so the horizontal scroll bar knows its range."""
        if self.lines:
            longest = max(
                range(len(self.lines)),
                key=lambda i: len(self.lines[i].text) + 3 * self.lines[i].text.count("\t"),
            )
            self.blockBoundingRect(self.document().findBlockByNumber(longest))

    def overview_row(self) -> int:
        return self.textCursor().blockNumber()

    def goto(self, row: int):
        self.setTextCursor(QTextCursor(self.document().findBlockByNumber(row)))
        self.centerCursor()

    def current_line_number(self) -> int | None:
        """Nearest real line number at the cursor, skipping alignment gaps."""
        row = self.textCursor().blockNumber()
        for index in (*range(row, len(self.lines)), *range(row - 1, -1, -1)):
            if 0 <= index < len(self.lines) and self.lines[index].number is not None:
                return self.lines[index].number
        return None


class CompareEditor(CodeEditor):
    """One side of the comparison: names react to the mouse, lines take comments."""

    pointed = Signal(int, int)
    asked = Signal(str, int, int)
    menu_wanted = Signal(int, int, QPoint)
    remark_wanted = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.remarks: dict[int, str] = {}
        self._gutter_row = -1
        self._link: tuple[int, int, int] | None = None
        self.has_names = False
        self.takes_remarks = False
        self.viewport().setMouseTracking(True)
        self.gutter.setMouseTracking(True)

    def set_lines(self, lines):
        self._link = None
        self._gutter_row = -1
        self.remarks = {}
        super().set_lines(lines)

    # places

    def place_at(self, point) -> tuple[int, int] | None:
        """(row, column) of the character under a point, or None beside the text."""
        cursor = self.cursorForPosition(point)
        block = cursor.block()
        area = self.blockBoundingGeometry(block).translated(self.contentOffset())
        if not area.top() <= point.y() <= area.bottom():
            return None
        end = QTextCursor(block)
        end.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        if point.x() > self.cursorRect(end).right() + 2 or not block.length() > 1:
            return None
        return block.blockNumber(), cursor.positionInBlock()

    def word(self, row: int, column: int) -> tuple[int, int] | None:
        """Start and length of the name at a place, counted like Qt does."""
        text = self.document().findBlockByNumber(row).text()
        index = character_index(text, column)
        for match in _WORD.finditer(text):
            if match.start() <= index <= match.end():
                if match[0].lstrip("$")[:1].isdigit():
                    return None
                return utf16_length(text[: match.start()]), utf16_length(match[0])
        return None

    def word_area(self, row: int, column: int) -> QRect:
        """The name at a place in screen coordinates."""
        start, length = self.word(row, column) or (column, 1)
        block = self.document().findBlockByNumber(row)
        cursor = QTextCursor(block)
        cursor.setPosition(block.position() + min(start, block.length() - 1))
        first = self.cursorRect(cursor)
        cursor.setPosition(block.position() + min(start + length, block.length() - 1))
        last = self.cursorRect(cursor)
        area = QRect(first.topLeft(), last.bottomRight()).normalized()
        return QRect(self.viewport().mapToGlobal(area.topLeft()), area.size())

    def current_place(self) -> tuple[int, int]:
        """The name to act on for a shortcut: under the mouse, otherwise at the cursor."""
        point = self.viewport().mapFromGlobal(QCursor.pos())
        if self.viewport().rect().contains(point) and self.viewport().underMouse():
            place = self.place_at(point)
            if place and self.word(*place):
                return place
        cursor = self.textCursor()
        cursor.setPosition(cursor.selectionStart())
        return cursor.blockNumber(), cursor.positionInBlock()

    def visible_rows(self) -> tuple[int, int]:
        first = self.firstVisibleBlock().blockNumber()
        height = max(1, round(self.blockBoundingRect(self.firstVisibleBlock()).height()))
        return first, first + self.viewport().height() // height

    # mouse

    def _set_link(self, place):
        found = None
        if place and self.has_names:
            word = self.word(*place)
            if word:
                found = (place[0], *word)
        if found == self._link:
            return
        self._link = found
        self.show_words([self.word_mark(*found, C.SIGNAL, underline=True)] if found else [])
        self.viewport().setCursor(
            Qt.CursorShape.PointingHandCursor if found else Qt.CursorShape.IBeamCursor
        )

    def mouseMoveEvent(self, event):
        place = self.place_at(event.position().toPoint())
        control = event.modifiers() & Qt.KeyboardModifier.ControlModifier
        self._set_link(place if control and not event.buttons() else None)
        if event.buttons():
            self.pointed.emit(-1, -1)
        else:
            self.pointed.emit(*(place or (-1, -1)))
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._set_link(None)
        self.pointed.emit(-1, -1)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        self.pointed.emit(-1, -1)
        if (
            event.button() == Qt.MouseButton.LeftButton
            and event.modifiers() == Qt.KeyboardModifier.ControlModifier
            and self.has_names
        ):
            place = self.place_at(event.position().toPoint())
            if place and self.word(*place):
                self._set_link(None)
                self.asked.emit("declaration", *place)
                event.accept()
                return
        super().mousePressEvent(event)

    def wheelEvent(self, event):
        self.pointed.emit(-1, -1)
        super().wheelEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Control:
            point = self.viewport().mapFromGlobal(QCursor.pos())
            if self.viewport().rect().contains(point):
                self._set_link(self.place_at(point))
        super().keyPressEvent(event)

    def keyReleaseEvent(self, event):
        if event.key() == Qt.Key.Key_Control:
            self._set_link(None)
        super().keyReleaseEvent(event)

    def contextMenuEvent(self, event):
        self.pointed.emit(-1, -1)
        self._set_link(None)
        cursor = self.cursorForPosition(event.pos())
        if not self.textCursor().hasSelection():
            self.setTextCursor(cursor)
        place = self.place_at(event.pos()) or (cursor.blockNumber(), -1)
        self.menu_wanted.emit(*place, event.globalPos())

    # comments

    def _gutter_line(self, point) -> int:
        if point is None or not self.takes_remarks:
            return -1
        row = self.cursorForPosition(QPoint(0, point.y())).blockNumber()
        block = self.document().findBlockByNumber(row)
        area = self.blockBoundingGeometry(block).translated(self.contentOffset())
        if not area.top() <= point.y() <= area.bottom():
            return -1
        return row if row < len(self.lines) and self.lines[row].number is not None else -1

    def gutter_moved(self, point):
        row = self._gutter_line(point)
        if row == self._gutter_row:
            return
        self._gutter_row = row
        self.gutter.setCursor(
            Qt.CursorShape.PointingHandCursor if row >= 0 else Qt.CursorShape.ArrowCursor
        )
        self.gutter.setToolTip(
            self.remarks.get(row) or ("Comment on this line" if row >= 0 else "")
        )
        self.gutter.update()

    def gutter_pressed(self, point):
        row = self._gutter_line(point)
        if row >= 0:
            self.remark_wanted.emit(row)

    def set_remarks(self, remarks: dict[int, str]):
        if remarks != self.remarks:
            self.remarks = remarks
            self.gutter.update()

    def paint_mark(self, painter, row, top, height):
        name, tone = "", ""
        if row in self.remarks:
            name, tone = "comment", "amber"
        elif row == self._gutter_row:
            name, tone = "comment-plus", "signal"
        if name:
            size = min(14, height)
            painter.fillRect(3, top, 18, height, QColor(C.GUTTER))
            painter.drawPixmap(
                5,
                top + (height - size) // 2,
                icons.pixmap(name, tone, size, self.devicePixelRatioF()),
            )


class ScopeBar(QWidget):
    """The class and function around the code on screen. A click goes to its first line."""

    picked = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.scopes: tuple[Scope, ...] = ()
        self._areas: list[tuple[QRect, Scope]] = []
        self._hover = -1
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(22)
        self.setAccessibleName("Function on screen")

    def set_scopes(self, scopes):
        scopes = tuple(scopes)
        if scopes == self.scopes:
            return
        self.scopes = scopes
        self._hover = -1
        self.setAccessibleDescription(" › ".join(s.label for s in scopes))
        self.update()

    def _font(self) -> QFont:
        font = QFont(MONO_FAMILY)
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setPointSizeF(8.5)
        return font

    def _layout(self) -> list[tuple[QRect, Scope, str]]:
        """Parts from the right end of the bar, the innermost first, as many as fit."""
        metrics = QFontMetrics(self._font())
        right, parts = self.width(), []
        for scope in reversed(self.scopes):
            gap = 16 if parts else 0
            room = right - gap - 20
            if room < 60:
                break
            text = scope.label if scope is self.scopes[-1] else scope.short
            shown = metrics.elidedText(text, Qt.TextElideMode.ElideRight, room)
            width = metrics.horizontalAdvance(shown) + 20
            parts.append((QRect(right - gap - width, 0, width, self.height()), scope, shown))
            right -= gap + width
        return parts[::-1]

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setFont(self._font())
        parts = self._layout()
        self._areas = [(area, scope) for area, scope, _ in parts]
        for i, (area, scope, text) in enumerate(parts):
            hovered = i == self._hover
            tone = "signal" if scope.kind == "function" else "dim"
            pixmap = icons.pixmap(
                SCOPE_ICONS.get(scope.kind, "braces"), tone, 14, self.devicePixelRatioF()
            )
            painter.drawPixmap(area.left(), (self.height() - 14) // 2, pixmap)
            painter.setPen(QColor(C.TEXT if hovered or i == len(parts) - 1 else C.DIM))
            painter.drawText(
                area.adjusted(19, 0, 4, 0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                text,
            )
            if i:
                painter.setPen(QColor(C.FAINT))
                painter.drawText(
                    QRect(area.left() - 13, 0, 10, self.height()),
                    Qt.AlignmentFlag.AlignCenter,
                    "›",
                )

    def _at(self, point) -> int:
        return next((i for i, (area, _) in enumerate(self._areas) if area.contains(point)), -1)

    def mouseMoveEvent(self, event):
        index = self._at(event.position().toPoint())
        if index != self._hover:
            self._hover = index
            self.setCursor(
                Qt.CursorShape.PointingHandCursor if index >= 0 else Qt.CursorShape.ArrowCursor
            )
            scope = self._areas[index][1] if index >= 0 else None
            self.setToolTip(f"{scope.label}\nLine {scope.line}" if scope else "")
            self.update()

    def leaveEvent(self, event):
        self._hover = -1
        self.update()

    def mousePressEvent(self, event):
        index = self._at(event.position().toPoint())
        if index >= 0 and event.button() == Qt.MouseButton.LeftButton:
            self.picked.emit(self._areas[index][1].line)


class DiffView(QWidget):
    visited = Signal(int)
    moved = Signal()
    # side, row and column of a name
    pointed = Signal(bool, int, int)
    asked = Signal(str, bool, int, int)
    menu_wanted = Signal(bool, int, int, QPoint)
    remark_wanted = Signal(bool, int)

    def __init__(self, parent=None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.old_label = QLabel("Current file")
        self.new_label = QLabel("After patch")
        self.removed_count = QLabel()
        self.added_count = QLabel()
        self.removed_count.setObjectName("removedCount")
        self.added_count.setObjectName("addedCount")
        self.change_count = QLabel()
        self.change_count.setObjectName("changeCount")
        self.summary = QWidget(self)
        summary_layout = QHBoxLayout(self.summary)
        summary_layout.setContentsMargins(0, 0, 0, 0)
        summary_layout.setSpacing(6)
        for label in (self.change_count, self.removed_count, self.added_count):
            summary_layout.addWidget(label)
        layout.addWidget(self.summary)
        self.panes = QStackedWidget(self)
        splitter = QSplitter(Qt.Orientation.Horizontal, self.panes)
        splitter.setHandleWidth(1)
        self.left, self.right = CompareEditor(), CompareEditor()
        self.scope_bars = (ScopeBar(), ScopeBar())
        self._search_editor = self.right
        self.left.installEventFilter(self)
        self.right.installEventFilter(self)
        self.left.setAccessibleName("Current file")
        self.right.setAccessibleName("File after applying patch")
        for editor, label, color, bar in (
            (self.left, self.old_label, C.REMOVED, self.scope_bars[0]),
            (self.right, self.new_label, C.ADDED, self.scope_bars[1]),
        ):
            pane = QWidget()
            splitter.addWidget(pane)
            column = QVBoxLayout(pane)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(0)
            label.setObjectName("paneTitle")
            header = QWidget(pane)
            header.setObjectName("paneHeader")
            row = QHBoxLayout(header)
            row.setContentsMargins(10, 0, 10, 0)
            row.setSpacing(0)
            swatch = QLabel()
            swatch.setFixedSize(8, 8)
            swatch.setObjectName("swatchNew" if color == C.ADDED else "swatchOld")
            row.addWidget(swatch)
            row.addWidget(label)
            row.addSpacing(8)
            row.addWidget(bar, 1)
            column.addWidget(header)
            column.addWidget(editor, 1)
            after = editor is self.right
            bar.picked.connect(partial(self.show_line, after=after, mark=False))
            editor.pointed.connect(partial(self.pointed.emit, after))
            editor.asked.connect(lambda what, r, c, a=after: self.asked.emit(what, a, r, c))
            editor.menu_wanted.connect(partial(self.menu_wanted.emit, after))
            editor.remark_wanted.connect(partial(self.remark_wanted.emit, after))
            editor.verticalScrollBar().valueChanged.connect(self._scrolled)
            editor.overview.setAccessibleName(f"{editor.accessibleName()} change overview")
            editor.overview.row_requested.connect(partial(self._overview_jump, editor))
        splitter.setSizes([600, 600])
        self.panes.addWidget(splitter)
        self.placeholder = QWidget(self.panes)
        self.placeholder.setObjectName("placeholder")
        column = QVBoxLayout(self.placeholder)
        column.addStretch()
        self.placeholder_icon = QLabel()
        self.placeholder_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.placeholder_text = QLabel()
        self.placeholder_text.setObjectName("dim")
        self.placeholder_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.placeholder_text.setWordWrap(True)
        self.placeholder_text.setTextFormat(Qt.TextFormat.PlainText)
        column.addWidget(self.placeholder_icon)
        column.addSpacing(6)
        column.addWidget(self.placeholder_text)
        column.addStretch()
        self.panes.addWidget(self.placeholder)
        self.panes.addWidget(self._build_formatted())
        layout.addWidget(self.panes, 1)
        self.note = QLabel("Open a patch to review its changes.")
        self.note.setObjectName("diffNote")
        self.note.setWordWrap(True)
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.note)
        self._syncing = False
        self._scope_timer = QTimer(self)
        self._scope_timer.setSingleShot(True)
        self._scope_timer.setInterval(15)
        self._scope_timer.timeout.connect(self._update_scopes)
        self._hold = QTimer(self)
        self._hold.setSingleShot(True)
        self._hold.setInterval(150)
        self._hold.timeout.connect(self._release)
        for a, b in ((self.left, self.right), (self.right, self.left)):
            a.verticalScrollBar().valueChanged.connect(partial(self._sync, b.verticalScrollBar()))
            a.horizontalScrollBar().valueChanged.connect(
                partial(self._sync, b.horizontalScrollBar())
            )
        self.rendered = Rendered((), (), (), "")
        self.blocks: tuple[tuple[int, int], ...] = ()
        self.change_index = -1
        self.raw_text = False
        self._stale = False

    def _build_formatted(self) -> QWidget:
        page = QWidget(self.panes)
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        header = QWidget(page)
        header.setObjectName("paneHeader")
        row = QHBoxLayout(header)
        row.setContentsMargins(0, 0, OVERVIEW_WIDTH, 0)
        row.setSpacing(0)
        self.formatted_labels = []
        for text, color in (("Current file", C.REMOVED), ("After patch", C.ADDED)):
            side = QWidget(header)
            side.setObjectName("paneSide")
            inner = QHBoxLayout(side)
            inner.setContentsMargins(10, 0, 10, 0)
            inner.setSpacing(0)
            swatch = QLabel()
            swatch.setFixedSize(8, 8)
            swatch.setObjectName("swatchNew" if color == C.ADDED else "swatchOld")
            label = QLabel(text)
            label.setObjectName("paneTitle")
            inner.addWidget(swatch)
            inner.addWidget(label, 1)
            row.addWidget(side, 1)
            self.formatted_labels.append(side)
        column.addWidget(header)
        self.formatted = FormattedView(page)
        self.formatted.setAccessibleName("Formatted comparison")
        self.formatted.change_requested.connect(self._formatted_jump)
        column.addWidget(self.formatted, 1)
        return page

    @property
    def shows_formatted(self) -> bool:
        return self.rendered.formatted is not None and not self.raw_text

    @property
    def changes(self) -> tuple[int, ...]:
        """First rows of the changes in the visible form of the file."""
        if self.shows_formatted:
            return tuple(start for start, _ in self.rendered.formatted.changes)
        return self.rendered.changes

    def change_lines(self) -> list[tuple[set[int], set[int]]]:
        """Changed source lines before and after the patch, for each visible change."""
        found = []
        if self.shows_formatted:
            for start, end in self.rendered.formatted.changes:
                rows = [r for r in self.rendered.formatted.rows[start:end] if r.kind != "equal"]
                found.append(
                    tuple(
                        {n + 1 for b in side if b is not None for n in range(b.start, b.end)}
                        for side in ([r.left for r in rows], [r.right for r in rows])
                    )
                )
            return found
        for start, end in self.blocks:
            found.append(
                tuple(
                    {line.number for line in lines[start:end] if line.number is not None}
                    for lines in (self.rendered.left, self.rendered.right)
                )
            )
        return found

    def set_raw_text(self, raw: bool, visited: set[int] = frozenset()) -> set[int]:
        """Switch between formatted and plain text and stay at the same change.

        Returns the visited changes in the new form: those whose lines were all seen before.
        """
        if raw == self.raw_text:
            return set(visited)
        old, index = self.change_lines(), self.change_index
        self.raw_text = raw
        if self.rendered.formatted is None:
            return set(visited)
        new = self.change_lines()

        def touching(lines):
            return [i for i, (a, b) in enumerate(old) if (a & lines[0]) or (b & lines[1])]

        carried = {
            i for i, lines in enumerate(new) if (seen := touching(lines)) and set(seen) <= visited
        }
        target = next((i for i, lines in enumerate(new) if index in touching(lines)), 0)
        self._show_form()
        if new:
            self.change_index = target
            self._jump_to(target)
        else:
            self.change_index = -1
            self._update_change_count()
        return carried

    def _show_form(self):
        """Fill and show the page for the current form; the other one is built when needed."""
        if self.shows_formatted:
            content = self.rendered.formatted
            if self._stale:
                self.formatted.show_content(content)
                self._stale = False
            self.formatted_labels[0].setVisible(not content.single or not self.rendered_after)
            self.formatted_labels[1].setVisible(not content.single or self.rendered_after)
            self.note.setText(content.note)
            self.panes.setCurrentIndex(2)
        else:
            self.note.setText(self.rendered.note)
            self.panes.setCurrentIndex(0)

    @property
    def rendered_after(self) -> bool:
        return any(line.number is not None for line in self.rendered.right)

    def _formatted_jump(self, index: int):
        self.change_index = index
        self._jump_to(index)

    def _jump_to(self, index: int):
        if self.shows_formatted:
            self.formatted.goto_change(index)
            self._update_change_count()
        else:
            self._jump(self.rendered.changes[index])

    def line_number(self, after: bool) -> int:
        """The source line the reader is looking at."""
        if self.shows_formatted:
            return self.formatted.line_number(after)
        return self.number_near(self.focus_row(), after)

    def number_near(self, row: int, after: bool) -> int:
        """The line number at a row, or the closest one below or above a gap."""
        lines = (self.right if after else self.left).lines
        for index in (*range(row, len(lines)), *range(min(row, len(lines)) - 1, -1, -1)):
            if lines[index].number is not None:
                return lines[index].number
        return 1

    def focus_row(self) -> int:
        """The row of the cursor while it is on screen, otherwise a row near the top."""
        editor = self._search_editor
        row = editor.textCursor().blockNumber()
        first, last = editor.visible_rows()
        return row if first <= row <= last else first + (last - first) // 4

    def source_place(self, after: bool, row: int, column: int) -> tuple[bool, int, int] | None:
        """(side, line, character) of a place. Unchanged lines count as the new side."""
        if self.rendered.limited:
            return None
        lines = (self.right if after else self.left).lines
        if not 0 <= row < len(lines) or lines[row].number is None:
            return None
        if not after and lines[row].kind == "equal" and row < len(self.right.lines):
            after, lines = True, self.right.lines
            if lines[row].number is None:
                return None
        return after, lines[row].number, character_index(lines[row].text, max(0, column))

    def show_line(
        self, line: int, after: bool = True, column: int = -1, length: int = 0, mark=True
    ):
        """Go to a source line, and point out some characters in it."""
        editor = self.right if after else self.left
        row = next((i for i, item in enumerate(editor.lines) if item.number == line), None)
        if row is None:
            return False
        self._overview_jump(editor, row)
        for side in self.editors():
            side.show_words([])
        if mark and column >= 0 and length:
            text = editor.lines[row].text
            begin = utf16_length(text[:column])
            size = utf16_length(text[column : column + length])
            editor.show_words([editor.word_mark(row, begin, size, C.SIGNAL_LINE)])
        editor.setFocus()
        return True

    def _scrolled(self, *_):
        self.pointed.emit(True, -1, -1)
        if not self._scope_timer.isActive():
            self._scope_timer.start()

    def _update_scopes(self):
        """Name the function of the current change, or of the code on screen."""
        for editor, bar, scopes in zip(
            self.editors(), self.scope_bars, self.rendered.outlines, strict=True
        ):
            if not scopes or self.shows_formatted:
                bar.set_scopes(())
                continue
            first, last = editor.visible_rows()
            start, end = editor.active
            row = start if first <= start < last else first + (last - first) // 4
            # a removed or added block has no line on the other side
            numbers = [item.number for item in editor.lines[row : max(end, row + 1)] if item.number]
            line = numbers[0] if numbers else self.number_near(row, editor is self.right)
            bar.set_scopes(chain(scopes, line))

    def editors(self):
        return (self.left, self.right)

    def _sync(self, target, value):
        # keep Qt's internal scroll/repaint signals; suppress only our feedback loop
        if self._syncing:
            return
        self._syncing = True
        try:
            target.setValue(value)
        finally:
            self._syncing = False

    def show_render(
        self,
        rendered: Rendered,
        line_counts: tuple[int, int] | None = None,
        start: str = "first",
    ):
        self.rendered = rendered
        data = OverviewData.from_render(rendered)
        ends = {block.start: block.end for block in data.blocks}
        self.blocks = tuple((row, ends.get(row, row + 1)) for row in rendered.changes)
        self.left.set_lines(rendered.left)
        self.right.set_lines(rendered.right)
        for editor in self.editors():
            editor.overview.set_data(data)
        if line_counts is None and not rendered.limited and data.rows:
            line_counts = (
                sum(block.removed for block in data.blocks),
                sum(block.added for block in data.blocks),
            )
        for label, sign, count, word in (
            (self.removed_count, "−", line_counts[0] if line_counts else None, "removed"),
            (self.added_count, "+", line_counts[1] if line_counts else None, "added"),
        ):
            label.setText(f"{sign}{count:,}" if count is not None else "")
            if label.property("zero") != (count == 0):
                label.setProperty("zero", count == 0)
                label.style().unpolish(label)
                label.style().polish(label)
            label.setToolTip(f"{count:,} lines {word} in this file" if count is not None else "")
            label.setAccessibleName(label.toolTip())
            label.setVisible(count is not None)
        self.note.setText(rendered.note)
        empty = not rendered.left and not rendered.right
        if empty:
            from .icons import pixmap

            self.placeholder_icon.setPixmap(
                pixmap("columns", "faint", 36, self.devicePixelRatioF())
            )
            self.placeholder_text.setText(rendered.note)
        self._stale = True
        if empty:
            self.panes.setCurrentIndex(1)
        else:
            self._show_form()
        self.note.setVisible(not empty)
        for editor in self.editors():
            editor.takes_remarks = not rendered.limited
        self.change_index = -1
        changes = self.changes
        if changes:
            self.change_index = len(changes) - 1 if start == "last" else 0
            self._jump_to(self.change_index)
        else:
            self._update_change_count()
        if not empty and not self.updatesEnabled():
            self._release()

    def _update_change_count(self):
        total = len(self.changes)
        noun = "change" if total == 1 else "changes"
        self.change_count.setText(
            f"{self.change_index + 1} / {total} {noun}"
            if total and self.change_index >= 0
            else f"{total} {noun}"
            if total
            else "Metadata preview"
            if self.rendered.limited
            else "No line changes"
            if self.rendered.left or self.rendered.right
            else ""
        )
        self.change_count.setToolTip("Highlighted change blocks in the selected file")
        index = self.change_index
        visible = not self.shows_formatted and 0 <= index < len(self.blocks)
        start, end = self.blocks[index] if visible else (-1, -1)
        for editor in self.editors():
            editor.set_active(start, end)
        self._scope_timer.start()
        if self.change_index >= 0:
            self.visited.emit(self.change_index)
        self.moved.emit()

    def clear(self, message: str, keep_picture: bool = False):
        """Empty both sides. With `keep_picture` the old code stays on screen for a moment, so
        a comparison that is ready soon replaces it without a flash."""
        if keep_picture and self.isVisible():
            self.setUpdatesEnabled(False)
            self._hold.start()
        self.show_render(Rendered((), (), (), message))

    def _release(self):
        self._hold.stop()
        self.setUpdatesEnabled(True)

    def at_edge(self, direction: int) -> bool:
        """True when moving further would leave this file's changes."""
        changes = self.changes
        if not changes:
            return True
        if self.change_index >= 0:
            return self.change_index == (len(changes) - 1 if direction > 0 else 0)
        row = self._search_editor.textCursor().blockNumber()
        return row >= changes[-1] if direction > 0 else row <= changes[0]

    def navigate(self, direction: int):
        if not self.changes or not direction:
            return
        if self.change_index >= 0:
            index = self.change_index + direction
        elif self.shows_formatted:
            index = 0 if direction > 0 else -1
        else:
            row = self._search_editor.textCursor().blockNumber()
            index = (
                bisect_right(self.rendered.changes, row)
                if direction > 0
                else bisect_left(self.rendered.changes, row) - 1
            )
        self.change_index = index % len(self.changes)
        self._jump_to(self.change_index)

    def _jump(self, row: int):
        # navigating a marker must preserve the user's horizontal position
        positions = [editor.horizontalScrollBar().value() for editor in self.editors()]
        self._syncing = True
        try:
            for editor, position in zip(self.editors(), positions, strict=True):
                editor.goto(row)
                editor.horizontalScrollBar().setValue(position)
        finally:
            self._syncing = False
        self._update_change_count()

    def _overview_jump(self, editor, row: int):
        self._search_editor = editor
        inside_change = any(
            lines[row].kind in ("added", "removed")
            for lines in (self.rendered.left, self.rendered.right)
            if 0 <= row < len(lines)
        )
        # free seeking must not mark the preceding change as already selected
        self.change_index = bisect_right(self.rendered.changes, row) - 1 if inside_change else -1
        self._jump(row)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.FocusIn and watched in (self.left, self.right):
            self._search_editor = watched
        return super().eventFilter(watched, event)

    def find(self, text: str) -> bool:
        if not text:
            return False
        if self.shows_formatted:
            if self.formatted.find(text):
                return True
            self.formatted.moveCursor(QTextCursor.MoveOperation.Start)
            return self.formatted.find(text)
        other = self.right if self._search_editor is self.left else self.left
        for editor in (self._search_editor, other):
            if editor.find(text):
                self._search_editor = editor
                return True
            editor.moveCursor(QTextCursor.MoveOperation.Start)
            if editor.find(text):
                self._search_editor = editor
                return True
        return False

    def focused_editor(self) -> CompareEditor:
        return self._search_editor


class SourceEditor(CodeEditor):
    """An editable code view with live line numbers and syntax colors."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.filename = ""
        self.setReadOnly(False)
        self.setUndoRedoEnabled(True)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(250)
        self._timer.timeout.connect(self._recolor)
        self.textChanged.connect(self._changed)

    def load(self, text: str, filename: str):
        from .diff import _syntax

        self.filename = filename
        syntax = _syntax(text, filename)
        self.blockSignals(True)
        self.set_lines(
            tuple(
                Line(line, i + 1, syntax=spans)
                for i, (line, spans) in enumerate(zip(text.split("\n"), syntax, strict=False))
            )
        )
        self.blockSignals(False)
        self.document().clearUndoRedoStacks()
        self.document().setModified(False)

    def _changed(self):
        count = self.blockCount()
        if count != len(self.lines):
            # every line keeps the colors it has until the timer looks at the text again
            self.lines = tuple(Line("", i + 1) for i in range(count))
            self._colored = bytearray(b"\1" * count)
            self.update_gutter_width()
            self.gutter.update()
        self._timer.start()

    def _recolor(self):
        from .diff import _syntax

        text = self.toPlainText()
        self.lines = tuple(
            Line("", i + 1, syntax=spans) for i, spans in enumerate(_syntax(text, self.filename))
        )
        self._colored = bytearray(len(self.lines))
        self.viewport().update()
        self.gutter.update()
