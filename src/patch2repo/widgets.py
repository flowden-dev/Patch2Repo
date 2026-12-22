from __future__ import annotations

from bisect import bisect_left, bisect_right
from functools import partial

from PySide6.QtCore import QEvent, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QPainter,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextCursor,
    QTextFormat,
    QTextOption,
)
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QSplitter,
    QStackedWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .diff import Line, Rendered
from .overview import ChangeOverview, OverviewData
from .theme import MONO_FAMILY, C


class Highlighter(QSyntaxHighlighter):
    def __init__(self, editor):
        super().__init__(editor.document())
        self.editor = editor
        self.formats: dict[tuple, QTextCharFormat] = {}

    def highlightBlock(self, text):
        row = self.currentBlock().blockNumber()
        if row >= len(self.editor.lines):
            return
        for span in self.editor.lines[row].syntax:
            key = (span.color, span.bold, span.italic)
            fmt = self.formats.get(key)
            if fmt is None:
                fmt = QTextCharFormat()
                fmt.setForeground(QColor(span.color))
                if span.bold:
                    fmt.setFontWeight(QFont.Weight.Bold)
                fmt.setFontItalic(span.italic)
                self.formats[key] = fmt
            self.setFormat(span.start, span.length, fmt)


class Gutter(QWidget):
    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor

    def sizeHint(self):
        return QSize(self.editor.gutter_width(), 0)

    def paintEvent(self, event):
        self.editor.paint_gutter(event)


class CodeEditor(QPlainTextEdit):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.lines: tuple[Line, ...] = ()
        self.active = (-1, -1)
        self.code_family = MONO_FAMILY
        self.setReadOnly(True)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.setFrameShape(QPlainTextEdit.Shape.NoFrame)
        self.setTabStopDistance(32)
        self.gutter = Gutter(self)
        self.overview = ChangeOverview(self)
        self.setVerticalScrollBar(self.overview)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.highlighter = Highlighter(self)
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
        self.setViewportMargins(self.gutter_width(), 0, 0, 0)

    def update_gutter(self, rect, dy):
        self.overview.update()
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
            top += height
            block = block.next()

    def set_active(self, start: int, end: int):
        if (start, end) != self.active:
            self.active = (start, end)
            self.gutter.update()

    def set_lines(self, lines: tuple[Line, ...]):
        self.setUpdatesEnabled(False)
        try:
            self.lines = lines
            self.active = (-1, -1)
            self.setPlainText("\n".join(line.text for line in lines))
            selections = []
            backgrounds = {
                "added": QBrush(QColor(C.ADDED_SOFT)),
                "removed": QBrush(QColor(C.REMOVED_SOFT)),
                "gap": QBrush(QColor(C.GAP), Qt.BrushStyle.BDiagPattern),
            }
            for i, line in enumerate(lines):
                block = self.document().findBlockByNumber(i)
                if line.kind in backgrounds:
                    selection = QTextEdit.ExtraSelection()
                    selection.cursor = QTextCursor(block)
                    selection.format.setBackground(backgrounds[line.kind])
                    selection.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
                    selections.append(selection)
                for start, length in line.emphasis:
                    selection = QTextEdit.ExtraSelection()
                    selection.cursor = QTextCursor(block)
                    selection.cursor.setPosition(block.position() + start)
                    selection.cursor.setPosition(
                        block.position() + start + length, QTextCursor.MoveMode.KeepAnchor
                    )
                    selection.format.setBackground(
                        QColor(C.ADDED_STRONG if line.kind == "added" else C.REMOVED_STRONG)
                    )
                    selections.append(selection)
            self.setExtraSelections(selections)
            self.highlighter.rehighlight()
            self.update_gutter_width()
        finally:
            self.setUpdatesEnabled(True)
        self.gutter.update()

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


class DiffView(QWidget):
    visited = Signal(int)
    moved = Signal()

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
        self.summary = QWidget()
        summary_layout = QHBoxLayout(self.summary)
        summary_layout.setContentsMargins(0, 0, 0, 0)
        summary_layout.setSpacing(6)
        for label in (self.change_count, self.removed_count, self.added_count):
            summary_layout.addWidget(label)
        layout.addWidget(self.summary)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setHandleWidth(1)
        self.left, self.right = CodeEditor(), CodeEditor()
        self._search_editor = self.right
        self.left.installEventFilter(self)
        self.right.installEventFilter(self)
        self.left.setAccessibleName("Current file")
        self.right.setAccessibleName("File after applying patch")
        for editor, label, color in (
            (self.left, self.old_label, C.REMOVED),
            (self.right, self.new_label, C.ADDED),
        ):
            pane = QWidget()
            column = QVBoxLayout(pane)
            column.setContentsMargins(0, 0, 0, 0)
            column.setSpacing(0)
            label.setObjectName("paneTitle")
            header = QWidget()
            header.setObjectName("paneHeader")
            row = QHBoxLayout(header)
            row.setContentsMargins(10, 0, 10, 0)
            row.setSpacing(0)
            swatch = QLabel()
            swatch.setFixedSize(8, 8)
            swatch.setStyleSheet(f"background: {color}; border-radius: 2px;")
            row.addWidget(swatch)
            row.addWidget(label, 1)
            column.addWidget(header)
            column.addWidget(editor, 1)
            splitter.addWidget(pane)
            editor.overview.setAccessibleName(f"{editor.accessibleName()} change overview")
            editor.overview.row_requested.connect(partial(self._overview_jump, editor))
        splitter.setSizes([600, 600])
        self.panes = QStackedWidget()
        self.panes.addWidget(splitter)
        self.placeholder = QWidget()
        self.placeholder.setStyleSheet(f"background: {C.CODE};")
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
        layout.addWidget(self.panes, 1)
        self.note = QLabel("Open a patch to review its changes.")
        self.note.setObjectName("diffNote")
        self.note.setWordWrap(True)
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.note)
        self._syncing = False
        for a, b in ((self.left, self.right), (self.right, self.left)):
            a.verticalScrollBar().valueChanged.connect(partial(self._sync, b.verticalScrollBar()))
            a.horizontalScrollBar().valueChanged.connect(
                partial(self._sync, b.horizontalScrollBar())
            )
        self.rendered = Rendered((), (), (), "")
        self.blocks: tuple[tuple[int, int], ...] = ()
        self.change_index = -1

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
        self.panes.setCurrentIndex(1 if empty else 0)
        self.note.setVisible(not empty)
        self.change_index = -1
        if rendered.changes:
            self.change_index = len(rendered.changes) - 1 if start == "last" else 0
            self._jump(rendered.changes[self.change_index])
        else:
            self._update_change_count()

    def _update_change_count(self):
        total = len(self.rendered.changes)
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
        start, end = self.blocks[index] if 0 <= index < len(self.blocks) else (-1, -1)
        for editor in self.editors():
            editor.set_active(start, end)
        if self.change_index >= 0:
            self.visited.emit(self.change_index)
        self.moved.emit()

    def clear(self, message: str):
        self.show_render(Rendered((), (), (), message))

    def at_edge(self, direction: int) -> bool:
        """True when moving further would leave this file's changes."""
        changes = self.rendered.changes
        if not changes:
            return True
        if self.change_index >= 0:
            return self.change_index == (len(changes) - 1 if direction > 0 else 0)
        row = self._search_editor.textCursor().blockNumber()
        return row >= changes[-1] if direction > 0 else row <= changes[0]

    def navigate(self, direction: int):
        if not self.rendered.changes or not direction:
            return
        if self.change_index >= 0:
            index = self.change_index + direction
        else:
            row = self._search_editor.textCursor().blockNumber()
            index = (
                bisect_right(self.rendered.changes, row)
                if direction > 0
                else bisect_left(self.rendered.changes, row) - 1
            )
        self.change_index = index % len(self.rendered.changes)
        row = self.rendered.changes[self.change_index]
        self._jump(row)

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

    def focused_editor(self) -> CodeEditor:
        return self._search_editor


class SourceEditor(CodeEditor):
    """An editable code view with live line numbers and syntax colors."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.filename = ""
        self._coloring = False
        self.setReadOnly(False)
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
        if self._coloring:
            return
        old = self.lines
        count = self.blockCount()
        if count != len(old):
            self.lines = tuple(
                Line("", i + 1, syntax=old[i].syntax if i < len(old) else ()) for i in range(count)
            )
            self.update_gutter_width()
            self.gutter.update()
        self._timer.start()

    def _recolor(self):
        from .diff import _syntax

        text = self.toPlainText()
        self.lines = tuple(
            Line("", i + 1, syntax=spans) for i, spans in enumerate(_syntax(text, self.filename))
        )
        self._coloring = True
        try:
            self.highlighter.rehighlight()
        finally:
            self._coloring = False
        self.gutter.update()
