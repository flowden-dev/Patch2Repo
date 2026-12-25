"""Small windows over the code: what a name is, where it is used, and review comments."""

from __future__ import annotations

import html
from dataclasses import dataclass
from functools import partial
from pathlib import PurePosixPath

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics, QGuiApplication, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .components import file_tag, fit_chip, mono, paint_tag
from .diff import Line, Rendered, character_index, highlighted, utf16_length
from .feedback import Remark
from .lookup import Found, Reference
from .overview import OverviewData
from .symbols import Declaration, is_keyword
from .theme import MONO_FAMILY, UI_FAMILY, C
from .widgets import CompareEditor

KIND_ICONS = {
    "function": "function",
    "class": "class",
    "enum": "enum",
    "namespace": "braces",
    "macro": "hash",
    "alias": "link",
    "type parameter": "class",
    "module": "archive",
    "value": "dot",
}
ROLE = Qt.ItemDataRole.UserRole
Edge = Qt.Edge
GAP = 6
# a popup below the name may get this low before it moves above it
ENOUGH = 300


def kind_icon(kind: str) -> str:
    return KIND_ICONS.get(kind, "variable")


def code_html(text: str, path: str) -> str:
    """Code with syntax colors for a label."""
    rows = []
    for line, spans in zip(text.split("\n"), highlighted(text, path), strict=False):
        data = line.encode("utf-16-le")
        cells, position = [], 0
        for start, length, color, _, _ in spans:
            begin, end = start * 2, (start + length) * 2
            cells.append(html.escape(data[position:begin].decode("utf-16-le", "replace")))
            part = html.escape(data[begin:end].decode("utf-16-le", "replace"))
            cells.append(f'<span style="color:{color}">{part}</span>')
            position = end
        cells.append(html.escape(data[position:].decode("utf-16-le", "replace")))
        rows.append("".join(cells))
    return (
        f"<pre style=\"font-family:'{MONO_FAMILY}'; font-size:9.5pt; margin:0; "
        f'white-space:pre-wrap">{"<br>".join(rows)}</pre>'
    )


def utf16_slice(text: str, start: int, length: int) -> str:
    """Part of a text, with a position and a length counted like Qt does."""
    return text[character_index(text, start) : character_index(text, start + length)]


def _tool(icon_name: str, tip: str, slot=None, tone: str = "dim") -> QToolButton:
    button = QToolButton()
    button.setObjectName("ghost")
    button.setIcon(icons.icon(icon_name, tone))
    button.setIconSize(QSize(16, 16))
    button.setToolTip(tip)
    button.setAccessibleName(tip.split(" · ")[0])
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    if slot:
        button.clicked.connect(slot)
    return button


class Panel(QWidget):
    """A frameless window with round corners."""

    def __init__(self, parent, kind=Qt.WindowType.Popup):
        super().__init__(
            parent,
            kind | Qt.WindowType.FramelessWindowHint | Qt.WindowType.NoDropShadowWindowHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.frame = QFrame()
        self.frame.setObjectName("popup")
        outer.addWidget(self.frame)

    def place(self, area: QRect, size: QSize, indent: int = 0):
        """Next to an area on screen without covering it: below if there is room, else above."""
        owner = self.parentWidget().window() if self.parentWidget() else None
        room = owner.frameGeometry() if owner else area
        screen = QGuiApplication.screenAt(area.center()) or QGuiApplication.primaryScreen()
        if screen:
            room = room.intersected(screen.availableGeometry()) if owner else screen.geometry()
        room = room.adjusted(8, 8, -8, -8)
        width, height = min(size.width(), room.width()), size.height()
        below, above = room.bottom() - area.bottom() - GAP, area.top() - GAP - room.top()
        if below >= min(height, ENOUGH) or below >= above:
            height = min(height, max(140, below))
            top = min(area.bottom() + GAP, room.bottom() - height)
        else:
            height = min(height, max(140, above))
            top = max(room.top(), area.top() - GAP - height)
        left = max(room.left(), min(area.left() - indent, room.right() - width))
        self.setGeometry(QRect(QPoint(left, top), QSize(width, height)))


class Grip(QWidget):
    """Moves its window with the mouse, or resizes it at the given edges."""

    CURSORS = {
        Edge.LeftEdge: Qt.CursorShape.SizeHorCursor,
        Edge.RightEdge: Qt.CursorShape.SizeHorCursor,
        Edge.TopEdge: Qt.CursorShape.SizeVerCursor,
        Edge.BottomEdge: Qt.CursorShape.SizeVerCursor,
        Edge.LeftEdge | Edge.TopEdge: Qt.CursorShape.SizeFDiagCursor,
        Edge.RightEdge | Edge.BottomEdge: Qt.CursorShape.SizeFDiagCursor,
        Edge.RightEdge | Edge.TopEdge: Qt.CursorShape.SizeBDiagCursor,
        Edge.LeftEdge | Edge.BottomEdge: Qt.CursorShape.SizeBDiagCursor,
    }

    def __init__(self, panel: LoosePanel, edges=None):
        super().__init__(panel)
        self.panel, self.edges = panel, edges
        self._from: tuple[QPoint, QRect] | None = None
        if edges is not None:
            self.setCursor(self.CURSORS[edges])

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._from = event.globalPosition().toPoint(), self.panel.geometry()
        event.accept()

    def mouseMoveEvent(self, event):
        if self._from is not None:
            start, area = self._from
            self.panel.dragged(area, event.globalPosition().toPoint() - start, self.edges)
        event.accept()

    def mouseReleaseEvent(self, event):
        self._from = None
        event.accept()

    def paintEvent(self, event):
        if self.edges != Edge.RightEdge | Edge.BottomEdge:
            return super().paintEvent(event)
        painter = QPainter(self)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(C.DIM))
        right, bottom = self.width() - 5, self.height() - 5
        for across, up in ((0, 0), (4, 0), (0, 4), (8, 0), (4, 4), (0, 8)):
            painter.drawRect(right - across, bottom - up, 1, 1)
        painter.end()


class LoosePanel(Panel):
    """A panel that the user can move and resize."""

    RIM, CORNER = 5, 14
    SMALLEST = QSize(620, 320)

    def __init__(self, parent):
        super().__init__(parent)
        self.placed = False
        self.setMinimumSize(self.SMALLEST)
        self.grips = [Grip(self, edges) for edges in Grip.CURSORS]

    def dragged(self, area: QRect, by: QPoint, edges):
        """`by` is the way of the mouse since the window was at `area`."""
        area = QRect(area)
        if edges is None:
            area.translate(by)
        else:
            if edges & Edge.LeftEdge:
                area.setLeft(min(area.left() + by.x(), area.right() - self.minimumWidth() + 1))
            if edges & Edge.RightEdge:
                area.setRight(max(area.right() + by.x(), area.left() + self.minimumWidth() - 1))
            if edges & Edge.TopEdge:
                area.setTop(min(area.top() + by.y(), area.bottom() - self.minimumHeight() + 1))
            if edges & Edge.BottomEdge:
                area.setBottom(max(area.bottom() + by.y(), area.top() + self.minimumHeight() - 1))
        self.placed = True
        self.setGeometry(reachable(area) if edges is None else area)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        width, height, rim, corner = self.width(), self.height(), self.RIM, self.CORNER
        for grip in self.grips:
            edges = grip.edges
            across = edges & (Edge.LeftEdge | Edge.RightEdge)
            along = edges & (Edge.TopEdge | Edge.BottomEdge)
            # small at the top, where the buttons are
            size = corner if edges & Edge.BottomEdge else 8
            wide = size if across and along else rim if across else width
            high = size if across and along else rim if along else height
            grip.setGeometry(
                width - wide if edges & Edge.RightEdge else 0,
                height - high if edges & Edge.BottomEdge else 0,
                wide,
                high,
            )
            grip.raise_()


def reachable(area: QRect) -> QRect:
    """Keeps the title of a window on a screen, so it can always be moved again."""
    screens = [screen.availableGeometry() for screen in QGuiApplication.screens()]
    title = QRect(area.left(), area.top(), area.width(), 36)
    for room in screens:
        seen = room.intersected(title)
        if seen.width() >= min(120, area.width()) and seen.height() >= 20:
            return area
    if not screens:
        return area
    room = min(screens, key=lambda r: (r.center() - title.center()).manhattanLength())
    return QRect(
        QPoint(
            max(room.left() + 120 - area.width(), min(area.left(), room.right() - 120)),
            max(room.top(), min(area.top(), room.bottom() - 36)),
        ),
        area.size(),
    )


class HoverCard(Panel):
    """The declaration of the name under the mouse, with its comment."""

    WIDTH = 620

    def __init__(self, parent):
        super().__init__(parent, Qt.WindowType.ToolTip)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        layout = QVBoxLayout(self.frame)
        layout.setContentsMargins(12, 10, 14, 10)
        layout.setSpacing(7)
        head = QHBoxLayout()
        head.setSpacing(9)
        self.icon = QLabel()
        self.icon.setFixedSize(16, 16)
        head.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        self.code = QLabel()
        self.code.setTextFormat(Qt.TextFormat.RichText)
        self.code.setWordWrap(True)
        head.addWidget(self.code, 1)
        layout.addLayout(head)
        self.doc = QLabel()
        self.doc.setObjectName("hoverDoc")
        self.doc.setTextFormat(Qt.TextFormat.PlainText)
        self.doc.setWordWrap(True)
        layout.addWidget(self.doc)
        self.where = QLabel()
        self.where.setObjectName("hoverPlace")
        self.where.setTextFormat(Qt.TextFormat.RichText)
        layout.addWidget(self.where)

    def show_found(self, found: Found, area: QRect):
        best = found.declarations[0]
        self.icon.setPixmap(
            icons.pixmap(kind_icon(best.kind), "signal", 16, self.devicePixelRatioF())
        )
        self.code.setText(code_html(best.signature, best.path))
        self.doc.setText(best.doc)
        self.doc.setVisible(bool(best.doc))
        self.where.setText(place_html(best, len(found.declarations) - 1))
        metrics = QFontMetrics(mono(9.5))
        longest = max(metrics.horizontalAdvance(s) for s in best.signature.split("\n"))
        words = QFontMetrics(self.doc.font())
        text = max((words.horizontalAdvance(s) for s in best.doc.split("\n")), default=0)
        foot = QFontMetrics(mono(8.5)).horizontalAdvance(best.path) + 190
        width = min(self.WIDTH, max(longest + 60, text + 40, foot))
        for label, room in ((self.code, width - 60), (self.doc, width - 28)):
            label.setFixedWidth(room)
        self.frame.layout().activate()
        self.place(area, QSize(width, self.frame.layout().heightForWidth(width) + 4), 12)
        self.show()


def place_html(d: Declaration, more: int = 0) -> str:
    parts = [f'<span style="color:{C.DIM}">{html.escape(d.path)}:{d.line}</span>']
    if d.removed:
        parts.append(f'<span style="color:{C.REMOVED}">removed by the patch</span>')
    elif d.changed:
        parts.append(f'<span style="color:{C.ADDED}">changed by the patch</span>')
    if more > 0:
        parts.append(f'<span style="color:{C.FAINT}">+{more} more</span>')
    return "&nbsp;&nbsp;&nbsp;".join(parts)


class PlaceDelegate(QStyledItemDelegate):
    """Rows of the reference list: a file, or a line of code with the name in color."""

    def sizeHint(self, option, index):
        kind = index.data(ROLE)[0]
        return QSize(100, 30 if kind == "file" else 25)

    def paint(self, painter, option, index):
        kind, item = index.data(ROLE)
        rect = option.rect
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if kind == "file":
            self._file(painter, rect, *item)
        else:
            if option.state & QStyle.StateFlag.State_Selected:
                painter.fillRect(rect, QColor(C.HOVER))
                painter.fillRect(QRect(rect.left(), rect.top(), 2, rect.height()), QColor(C.SIGNAL))
            elif option.state & QStyle.StateFlag.State_MouseOver:
                painter.fillRect(rect, QColor(C.RAISED))
            self._line(painter, rect, *item)
        painter.restore()

    @staticmethod
    def _file(painter, rect, path: str, count: int):
        tag, color = file_tag(path)
        chip = QRectF(rect.left() + 10, rect.center().y() - 7, 28, 15)
        paint_tag(painter, chip, tag, color)
        place = PurePosixPath(path)
        name_font, small = mono(9, True), mono(8)
        x, room = int(chip.right()) + 8, rect.right() - int(chip.right()) - 40
        metrics = QFontMetrics(name_font)
        name = metrics.elidedText(place.name, Qt.TextElideMode.ElideMiddle, room)
        painter.setFont(name_font)
        painter.setPen(QColor(C.TEXT))
        painter.drawText(QRect(x, rect.top(), room, rect.height()), _MIDDLE, name)
        used = metrics.horizontalAdvance(name) + 10
        folder = "" if str(place.parent) == "." else str(place.parent)
        if folder and room - used > 40:
            painter.setFont(small)
            painter.setPen(QColor(C.FAINT))
            shown = QFontMetrics(small).elidedText(folder, Qt.TextElideMode.ElideLeft, room - used)
            painter.drawText(
                QRect(x + used, rect.top(), room - used, rect.height()), _MIDDLE, shown
            )
        painter.setFont(small)
        painter.setPen(QColor(C.DIM))
        painter.drawText(
            rect.adjusted(0, 0, -10, 0), _MIDDLE | Qt.AlignmentFlag.AlignRight, str(count)
        )

    @staticmethod
    def _line(painter, rect, icon: str, tone: str, reference: Reference):
        icons.icon(icon, tone).paint(
            painter, QRect(rect.left() + 12, rect.center().y() - 6, 13, 13)
        )
        font, bold = mono(8.75), mono(8.75, True)
        metrics = QFontMetrics(font)
        painter.setFont(font)
        painter.setPen(QColor(C.FAINT))
        number = QRect(rect.left() + 28, rect.top(), 42, rect.height())
        painter.drawText(number, _MIDDLE | Qt.AlignmentFlag.AlignRight, str(reference.line))
        x, right = rect.left() + 80, rect.right() - 8
        lead = len(reference.text) - len(reference.text.lstrip())
        head = reference.text[lead : reference.column].expandtabs(4)
        name = reference.text[reference.column : reference.column + reference.length]
        tail = reference.text[reference.column + reference.length :].rstrip().expandtabs(4)[:300]
        width = QFontMetrics(bold).horizontalAdvance(name)
        # the name has to stay visible, so a long beginning is cut on its left
        head = metrics.elidedText(
            head,
            Qt.TextElideMode.ElideLeft,
            max(30, min(right - x - width - 40, (right - x) * 2 // 3)),
        )
        for text, used, color in ((head, font, C.DIM), (name, bold, C.SIGNAL), (tail, font, C.DIM)):
            room = right - x
            if room <= 4 or not text:
                continue
            painter.setFont(used)
            painter.setPen(QColor(color))
            shown = QFontMetrics(used)
            painter.drawText(
                QRect(x, rect.top(), room, rect.height()),
                _MIDDLE,
                shown.elidedText(text, Qt.TextElideMode.ElideRight, room),
            )
            x += shown.horizontalAdvance(text)


_MIDDLE = Qt.AlignmentFlag.AlignVCenter


@dataclass
class Step:
    """One name that was looked up, and how it was left."""

    found: Found
    mode: str
    row: int = -1
    untouched: bool = False


class PeekPopup(LoosePanel):
    """Declarations and references of a name with the code around them.

    `tools` answers questions about names and opens places; see CodeTools."""

    LARGEST = QSize(1560, 980)
    LIST_WIDTH = 440
    KEPT = 60

    def __init__(self, parent, tools):
        super().__init__(parent)
        self.tools = tools
        self.found: Found | None = None
        self.mode = "declaration"
        self.steps: list[Step] = []
        self.at = -1
        self._lost = False
        self._shown = ("", True)
        self._frame_number = 0
        layout = QVBoxLayout(self.frame)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)
        layout.addWidget(self._build_head())
        self.list = QListWidget()
        self.list.setObjectName("places")
        self.list.setItemDelegate(PlaceDelegate(self.list))
        self.list.setMouseTracking(True)
        self.list.setMinimumWidth(200)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.currentItemChanged.connect(self._picked)
        self.list.itemDoubleClicked.connect(lambda *_: self.go())
        self.code = CompareEditor()
        self.code.has_names = True
        self.code.asked.connect(self._asked)
        self.code.menu_wanted.connect(self._menu)
        self.code.setObjectName("peekCode")
        self.code.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.message = QLabel()
        self.message.setObjectName("dim")
        self.message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.message.setWordWrap(True)
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.pages = QStackedWidget()
        self.pages.setMinimumWidth(240)
        self.pages.addWidget(self.code)
        self.pages.addWidget(self.message)
        self.body = QSplitter(Qt.Orientation.Horizontal)
        self.body.setHandleWidth(1)
        self.body.setChildrenCollapsible(False)
        self.body.addWidget(self.list)
        self.body.addWidget(self.pages)
        self.body.setStretchFactor(0, 0)
        self.body.setStretchFactor(1, 1)
        self.body.splitterMoved.connect(self._divided)
        # the rim is where the mouse resizes the window
        rim = QHBoxLayout()
        rim.setContentsMargins(self.RIM - 1, 0, self.RIM - 1, 0)
        rim.addWidget(self.body)
        layout.addLayout(rim, 1)
        foot = QWidget()
        foot.setObjectName("popupFoot")
        row = QHBoxLayout(foot)
        row.setContentsMargins(12, 4, 20, 5)
        self.where = QLabel()
        self.where.setObjectName("hoverPlace")
        self.where.setTextFormat(Qt.TextFormat.RichText)
        self.extra = QLabel()
        self.extra.setObjectName("faint")
        self.extra.setTextFormat(Qt.TextFormat.PlainText)
        row.addWidget(self.where, 1)
        row.addWidget(self.extra)
        layout.addWidget(foot)
        self._list_width = self.LIST_WIDTH
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._spin)
        for keys, slot in (
            ("F12", lambda: self._asked("declaration")),
            ("Shift+F12", lambda: self._asked("references")),
            ("Alt+Left", self.back),
            ("Backspace", self.back),
            ("Alt+Right", self.forward),
            ("Ctrl+E", self.open_editor),
        ):
            QShortcut(QKeySequence(keys), self, slot)
        for part in (self.list, self.code, self.list.viewport(), self.code.viewport()):
            part.installEventFilter(self)
        self._update_arrows()

    def _build_head(self):
        head = Grip(self)
        head.setObjectName("popupHead")
        head.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        row = QHBoxLayout(head)
        row.setContentsMargins(8, 6, 8, 6)
        row.setSpacing(7)
        self.back_button = _tool("arrow-left", "Back · Alt+Left", self.back)
        self.forward_button = _tool("arrow-right", "Forward · Alt+Right", self.forward)
        self.icon = QLabel()
        self.icon.setFixedSize(18, 18)
        self.title = QLabel()
        self.title.setObjectName("popupTitle")
        self.title.setTextFormat(Qt.TextFormat.RichText)
        # the mouse moves the window here as well
        self.title.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        row.addWidget(self.back_button)
        row.addWidget(self.forward_button)
        row.addSpacing(3)
        row.addWidget(self.icon)
        row.addWidget(self.title)
        row.addSpacing(8)
        self.declaration_chip = self._chip("declaration", "Declaration · F12")
        self.references_chip = self._chip("references", "References in the repository · Shift+F12")
        self.untouched_chip = self._chip("ring", "Only places the patch does not change", "warn")
        self.untouched_chip.setObjectName("chipWarn")
        self.declaration_chip.clicked.connect(lambda: self.show_mode("declaration"))
        self.references_chip.clicked.connect(lambda: self.show_mode("references"))
        self.untouched_chip.clicked.connect(lambda: self.show_mode("references"))
        for chip in (self.declaration_chip, self.references_chip, self.untouched_chip):
            row.addWidget(chip)
        row.addStretch()
        self.go_button = _tool("columns", "Show in the comparison · Enter", self.go, "signal")
        self.editor_button = _tool("code", "Open in editor · Ctrl+E", self.open_editor)
        self.close_button = _tool("x", "Close · Esc", self.close)
        for button in (self.go_button, self.editor_button, self.close_button):
            row.addWidget(button)
        return head

    @staticmethod
    def _chip(icon_name: str, tip: str, tone: str = "dim") -> QToolButton:
        chip = QToolButton()
        chip.setObjectName("chip")
        chip.setCheckable(True)
        chip.setIcon(icons.icon(icon_name, tone))
        chip.setIconSize(QSize(14, 14))
        chip.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        chip.setToolTip(tip)
        chip.setAccessibleName(tip.split(" · ")[0])
        chip.setCursor(Qt.CursorShape.PointingHandCursor)
        chip.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        return chip

    # the names that were looked up

    def begin(self, mode: str):
        """Open the window for a new question. `arrived` or `show_problem` brings the answer."""
        self._leave()
        self.found, self.mode, self._lost = None, mode, True
        self.untouched_chip.setChecked(False)
        self._wait("Searching…")
        if not self.isVisible():
            self.tools.dress(self.code)
            self._take_place()
            self.show()
        self.code.setFocus()

    def arrived(self, found: Found):
        """A new name goes behind the one on screen, like a page in a browser."""
        del self.steps[self.at + 1 :]
        if self.steps and self.steps[-1].found == found:
            self.steps.pop()
        self.steps.append(Step(found, self.mode))
        del self.steps[: -self.KEPT]
        self._show(len(self.steps) - 1)

    def _leave(self):
        if self.found is not None and 0 <= self.at < len(self.steps):
            step = self.steps[self.at]
            step.mode, step.row = self.mode, self.list.currentRow()
            step.untouched = self.untouched_chip.isChecked()

    def _show(self, at: int):
        self.at, self._lost = at, False
        step = self.steps[at]
        self.untouched_chip.setChecked(step.untouched)
        self.mode = step.mode
        self.show_found(step.found, step.row)

    def back(self):
        if self.back_button.isEnabled():
            self._leave()
            self._show(self.at if self._lost else self.at - 1)

    def forward(self):
        if self.forward_button.isEnabled():
            self._leave()
            self._show(self.at + 1)

    def forget(self):
        """The patch or its files are different now, so earlier answers may be wrong."""
        self.steps.clear()
        self.at = -1
        self._shown = ("", True)
        self._update_arrows()

    def _update_arrows(self):
        searching = self._timer.isActive()
        self.back_button.setEnabled(not searching and (self.at > 0 or self._lost and self.at == 0))
        self.forward_button.setEnabled(
            not searching and not self._lost and self.at < len(self.steps) - 1
        )

    # content

    def _wait(self, text: str):
        self.list.blockSignals(True)
        self.list.clear()
        self.list.blockSignals(False)
        self.message.setText(text)
        self.pages.setCurrentIndex(1)
        self.title.setText(f'<span style="color:{C.DIM}">{html.escape(text)}</span>')
        for part in (self.declaration_chip, self.references_chip, self.untouched_chip):
            part.hide()
        for part in (self.go_button, self.editor_button):
            part.setEnabled(False)
        self.where.clear()
        self.extra.clear()
        self.list.setVisible(self.mode == "references")
        self._divide()
        self._timer.start()
        self._update_arrows()
        self._spin()

    def _spin(self):
        self._frame_number += 1
        frames = icons.spinner("signal", 18, self.devicePixelRatioF())
        self.icon.setPixmap(frames[self._frame_number % icons.SPINNER_FRAMES])

    def show_found(self, found: Found, row: int = -1):
        self._timer.stop()
        self._update_arrows()
        self.found = found
        best = found.declarations[0] if found.declarations else None
        kind = best.kind if best else ""
        self.icon.setPixmap(
            icons.pixmap(
                kind_icon(kind) if kind else "search", "signal", 18, self.devicePixelRatioF()
            )
        )
        owner = (
            f'<span style="color:{C.DIM}">{html.escape(best.container)} › </span>'
            if (best and best.container)
            else ""
        )
        self.title.setText(f"{owner}<b>{html.escape(found.name)}</b>")
        self.show_mode(self.mode, row)

    def show_problem(self, text: str):
        self._timer.stop()
        self._update_arrows()
        self.icon.setPixmap(icons.pixmap("info", "dim", 18, self.devicePixelRatioF()))
        self.title.clear()
        self.message.setText(text)

    def _references(self) -> tuple[Reference, ...]:
        if self.untouched_chip.isChecked():
            return self.found.untouched
        return self.found.references

    def show_mode(self, mode: str, row: int = -1):
        if self.found is None:
            return
        self.mode = mode
        found = self.found
        declarations, references = found.declarations, found.references
        count = len(declarations)
        self.declaration_chip.setText(f" {count}" if count > 1 else "")
        self.declaration_chip.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
            if count > 1
            else Qt.ToolButtonStyle.ToolButtonIconOnly
        )
        self.references_chip.setText(f" {len(references)}{'+' if found.limited else ''}")
        self.untouched_chip.setText(f" {len(found.untouched)} not changed")
        for chip in (self.declaration_chip, self.references_chip, self.untouched_chip):
            fit_chip(chip)
        self.declaration_chip.setChecked(mode == "declaration")
        self.references_chip.setChecked(mode == "references")
        self.declaration_chip.setVisible(bool(declarations))
        self.references_chip.setVisible(bool(references))
        self.untouched_chip.setVisible(mode == "references" and bool(found.untouched))
        notes = []
        if mode == "references" and found.in_text:
            notes.append(f"{found.in_text} more in comments and text")
        if mode == "references" and found.elsewhere:
            notes.append(f"{found.elsewhere} in other languages")
        if found.limited:
            notes.append("Too many matches, not all are listed")
        self.extra.setText("   ".join(notes))
        self._fill(mode)
        self.list.setVisible(mode == "references" or count > 1)
        self._divide()
        first = next((i for i in range(self.list.count()) if self._entry(i)[0] != "file"), -1)
        if row < 0 and mode == "references":
            # start with a place that needs a look, if there is one
            row = next(
                (
                    i
                    for i in range(self.list.count())
                    if self._entry(i)[0] == "reference" and self._entry(i)[1][1] == "warn"
                ),
                first,
            )
        row = row if row >= 0 else first
        if row < 0:
            self.pages.setCurrentIndex(1)
            self.where.clear()
            for button in (self.go_button, self.editor_button):
                button.setEnabled(False)
            self.message.setText(
                f"No reference to {found.name} was found."
                if mode == "references"
                else f"{found.name} is not declared in {self.tools.repository_name()}.\n"
                "It probably comes from a library."
            )
            return
        self.list.setCurrentRow(row)
        (self.list if self.list.isVisibleTo(self) else self.code).setFocus()

    def _entry(self, row: int):
        return self.list.item(row).data(ROLE)

    def _fill(self, mode: str):
        self.list.blockSignals(True)
        self.list.clear()
        if mode == "declaration":
            for d in self.found.declarations:
                words = d.signature.split("\n")
                text = next((s for s in words if self.found.name in s), words[0]).strip()
                at = max(0, text.find(self.found.name))
                shown = Reference(d.path, d.line, at, len(self.found.name), text)
                tone = "error" if d.removed else "signal" if d.definition else "dim"
                self._add_file(d.path, sum(o.path == d.path for o in self.found.declarations))
                self._add("declaration", (kind_icon(d.kind), tone, shown), d)
        else:
            references = self._references()
            untouched = set(self.found.untouched)
            counts: dict[str, int] = {}
            for reference in references:
                counts[reference.path] = counts.get(reference.path, 0) + 1
            for reference in references:
                self._add_file(reference.path, counts[reference.path])
                look = (
                    ("declaration", "warn" if reference in untouched else "signal")
                    if reference.declaration
                    else ("check-circle", "ok")
                    if reference.changed
                    else ("ring", "warn")
                )
                self._add("reference", (*look, reference), reference)
        self.list.blockSignals(False)

    def _add_file(self, path: str, count: int):
        for i in range(self.list.count() - 1, -1, -1):
            kind, item = self._entry(i)
            if kind == "file":
                if item[0] == path:
                    return
                break
        item = QListWidgetItem()
        item.setData(ROLE, ("file", (path, count)))
        item.setFlags(Qt.ItemFlag.NoItemFlags)
        item.setToolTip(path)
        self.list.addItem(item)

    def _add(self, kind: str, look: tuple, source):
        item = QListWidgetItem()
        item.setData(ROLE, (kind, look))
        item.setData(ROLE + 1, source)
        words = {"check-circle": "Changed by the patch", "ring": "Not changed by the patch"}
        if look[:2] == ("declaration", "warn"):
            words["declaration"] = "Declaration, not changed by the patch"
        where = f" · {source.scope}" if isinstance(source, Reference) and source.scope else ""
        item.setToolTip(words.get(look[0], "Declaration") + where)
        self.list.addItem(item)

    def current(self):
        """The selected declaration or reference."""
        item = self.list.currentItem()
        return item.data(ROLE + 1) if item is not None else None

    def _picked(self, *_):
        entry = self.current()
        if entry is None or self.found is None:
            return
        after = self.found.after and not getattr(entry, "removed", False)
        declaration = entry if isinstance(entry, Declaration) else None
        self.where.setText(
            place_html(declaration)
            if declaration
            else f'<span style="color:{C.DIM}">{html.escape(entry.path)}:{entry.line}</span>'
            + (
                f'&nbsp;&nbsp;&nbsp;<span style="color:{C.FAINT}">{html.escape(entry.scope)}</span>'
                if entry.scope
                else ""
            )
        )
        self.go_button.setEnabled(self.tools.can_show(entry.path, after))
        self.editor_button.setEnabled(True)
        if self._shown == (entry.path, after) and self.pages.currentIndex() == 0:
            self._point(entry)
            return
        self.tools.load(entry.path, after, lambda lines: self._loaded(entry, after, lines))

    def _loaded(self, entry, after: bool, lines: tuple[Line, ...] | None):
        if self.current() is not entry:
            return
        if not lines:
            self.message.setText("This file cannot be shown.")
            self.pages.setCurrentIndex(1)
            return
        self._shown = (entry.path, after)
        self.code.set_lines(lines)
        self.code.overview.set_data(OverviewData.from_render(Rendered((), lines, (), "")))
        self.pages.setCurrentIndex(0)
        self._point(entry)

    def _point(self, entry):
        row = next((i for i, line in enumerate(self.code.lines) if line.number == entry.line), 0)
        text = self.code.lines[row].text if self.code.lines else ""
        name = self.found.name
        at = entry.column if isinstance(entry, Reference) else text.find(name)
        self.code.goto(row)
        self.code.set_active(row, row + 1)
        if at >= 0:
            begin, size = utf16_length(text[:at]), utf16_length(name)
            cursor = self.code.textCursor()
            cursor.setPosition(cursor.block().position() + begin)
            self.code.setTextCursor(cursor)
            self.code.show_words([self.code.word_mark(row, begin, size, C.SIGNAL_LINE)])

    # actions

    def _asked(self, mode: str, row: int = -1, column: int = -1):
        """Follow a name inside the shown code."""
        if self.found is None or not self.code.lines or self.pages.currentIndex() != 0:
            return
        by_key = row < 0
        if by_key:
            row, column = self.code.current_place()
        word = self.code.word(row, column)
        text = self.code.document().findBlockByNumber(row).text()
        name = utf16_slice(text, *word) if word else ""
        if not word or by_key and (name == self.found.name or is_keyword(name, self._shown[0])):
            self.show_mode(mode)
            return
        line = self.code.lines[row]
        path, after = self._shown
        self.begin(mode)
        self.tools.search(path, after, line, column, self.arrived, self._failed)

    def _failed(self, text: str):
        """A keyword or another word without a declaration: stay where we were."""
        if self.steps:
            self._show(self.at)
            self.extra.setText(text)
        else:
            self.show_problem(text)

    def _menu(self, row: int, column: int, point: QPoint):
        named = column >= 0 and self.found is not None and self.code.word(row, column) is not None
        menu = QMenu(self)
        for icon, text, mode in (
            ("declaration", "Show declaration\tF12", "declaration"),
            ("references", "Find references\tShift+F12", "references"),
        ):
            action = menu.addAction(icons.icon(icon, "signal"), text)
            action.setEnabled(named)
            action.triggered.connect(partial(self._asked, mode, row, column))
        menu.addSeparator()
        action = menu.addAction(icons.icon("copy"), "Copy\tCtrl+C")
        action.setEnabled(self.code.textCursor().hasSelection())
        action.triggered.connect(self.code.copy)
        menu.exec(point)
        menu.deleteLater()

    def go(self):
        entry = self.current()
        if entry is None or self.found is None:
            return
        after = self.found.after and not getattr(entry, "removed", False)
        name = self.found.name
        column = entry.column if isinstance(entry, Reference) else -1
        self.close()
        if self.tools.can_show(entry.path, after):
            self.tools.show_place(entry.path, entry.line, after, column, name)
        else:
            self.tools.open_editor(entry.path, entry.line)

    def open_editor(self):
        entry = self.current()
        if entry is not None:
            self.close()
            self.tools.open_editor(entry.path, entry.line)

    # window

    def _take_place(self):
        """Where the user left it, otherwise large and in the middle of the main window."""
        saved = self.tools.place()
        if saved:
            left, top, width, height, self._list_width = saved
            area = QRect(left, top, width, height)
            screen = QGuiApplication.screenAt(area.center()) or QGuiApplication.primaryScreen()
            if screen:
                area.setSize(area.size().boundedTo(screen.availableGeometry().size()))
            area = reachable(area)
        else:
            owner = self.parentWidget().window()
            screen = owner.screen()
            room = owner.frameGeometry()
            if screen and room.intersects(screen.availableGeometry()):
                room = room.intersected(screen.availableGeometry())
            size = QSize(room.width() * 88 // 100, room.height() * 82 // 100)
            area = QRect(QPoint(0, 0), size.boundedTo(self.LARGEST).expandedTo(self.SMALLEST))
            area.moveCenter(room.center())
            self._list_width = min(self.LIST_WIDTH, area.width() * 36 // 100)
        self.placed = False
        self.setGeometry(area)
        self._divide()

    def _divided(self, *_):
        self._list_width = self.body.sizes()[0]
        self.placed = True

    def _divide(self):
        """The list keeps its width, the code gets the rest."""
        if self.list.isVisibleTo(self):
            room = self.width() - 2 * self.RIM
            wide = max(200, min(self._list_width, room - 240))
            self.body.setSizes([wide, room - wide])

    def closeEvent(self, event):
        self._timer.stop()
        self._leave()
        if self.placed:
            area = self.geometry()
            self.tools.keep_place(
                [area.left(), area.top(), area.width(), area.height(), self._list_width]
            )
        self.tools.closed()
        super().closeEvent(event)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self.close()
                return True
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.go()
                return True
        if event.type() == QEvent.Type.MouseButtonPress:
            # the side buttons of a mouse
            if event.button() == Qt.MouseButton.BackButton:
                self.back()
                return True
            if event.button() == Qt.MouseButton.ForwardButton:
                self.forward()
                return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)


class RemarkPopup(Panel):
    """Writes or changes a comment on some lines. Clicking elsewhere keeps the text."""

    saved = Signal(str)
    deleted = Signal()

    def __init__(self, parent, title: str, text: str = ""):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self._original = text
        self._done = False
        layout = QVBoxLayout(self.frame)
        layout.setContentsMargins(12, 9, 9, 9)
        layout.setSpacing(7)
        head = QHBoxLayout()
        head.setSpacing(8)
        icon = QLabel()
        icon.setPixmap(icons.pixmap("comment", "amber", 16, self.devicePixelRatioF()))
        label = QLabel(title)
        label.setObjectName("hoverPlace")
        label.setTextFormat(Qt.TextFormat.PlainText)
        head.addWidget(icon)
        head.addWidget(label, 1)
        self.delete_button = _tool("trash", "Delete the comment", self._delete)
        self.delete_button.setVisible(bool(text))
        self.close_button = _tool("x", "Cancel · Esc", self.cancel)
        head.addWidget(self.delete_button)
        head.addWidget(self.close_button)
        layout.addLayout(head)
        self.editor = QPlainTextEdit(text)
        self.editor.setObjectName("commitEditor")
        self.editor.setPlaceholderText("Ask a question or say what to change")
        self.editor.installEventFilter(self)
        layout.addWidget(self.editor, 1)
        foot = QHBoxLayout()
        foot.addStretch()
        self.save_button = QPushButton(icons.icon("check", "signal"), " Save")
        self.save_button.setObjectName("batch")
        self.save_button.setToolTip("Save the comment · Ctrl+Enter")
        self.save_button.clicked.connect(self.close)
        foot.addWidget(self.save_button)
        layout.addLayout(foot)
        self.editor.moveCursor(self.editor.textCursor().MoveOperation.End)

    def open_at(self, area: QRect):
        self.place(area, QSize(460, 168), 0)
        self.show()
        self.editor.setFocus()

    def cancel(self):
        self._done = True
        self.close()

    def _delete(self):
        self._done = True
        self.deleted.emit()
        self.close()

    def closeEvent(self, event):
        if not self._done:
            self._done = True
            text = self.editor.toPlainText().strip()
            if text and text != self._original:
                self.saved.emit(text)
            elif not text and self._original:
                self.deleted.emit()
        super().closeEvent(event)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Escape:
                self.cancel()
                return True
            enter = event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            if enter and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                self.close()
                return True
        return super().eventFilter(watched, event)


class RemarkRow(QFrame):
    picked = Signal()
    deleted = Signal()

    def __init__(self, remark: Remark):
        super().__init__()
        self.setObjectName("remarkRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 6, 8)
        row.setSpacing(9)
        icon = QLabel()
        icon.setPixmap(icons.pixmap("comment", "amber", 14, self.devicePixelRatioF()))
        row.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
        name = PurePosixPath(remark.path).name
        text = html.escape(remark.text).replace("\n", "<br>")
        label = QLabel(
            f"<span style=\"font-family:'{MONO_FAMILY}'; font-size:8.5pt; color:{C.DIM}\">"
            f"{html.escape(name)}, {remark.where}</span>"
            f"<div style=\"font-family:'{UI_FAMILY}'\">{text}</div>"
        )
        label.setTextFormat(Qt.TextFormat.RichText)
        label.setWordWrap(True)
        label.setToolTip(remark.path)
        row.addWidget(label, 1)
        row.addWidget(
            _tool("trash", "Delete the comment", self.deleted.emit), 0, Qt.AlignmentFlag.AlignTop
        )

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.picked.emit()


class RemarksPopup(Panel):
    """All comments of a patch."""

    picked = Signal(int)
    deleted = Signal(int)
    copy_requested = Signal()
    clear_requested = Signal()

    def __init__(self, parent, remarks: list[Remark]):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        layout = QVBoxLayout(self.frame)
        layout.setContentsMargins(1, 1, 1, 1)
        layout.setSpacing(0)
        head = QWidget()
        head.setObjectName("popupHead")
        row = QHBoxLayout(head)
        row.setContentsMargins(12, 7, 7, 7)
        title = QLabel(f"<b>Comments</b>&nbsp;&nbsp;{len(remarks)}")
        title.setObjectName("popupTitle")
        row.addWidget(title, 1)
        self.clear_button = _tool("trash", "Delete all comments", self._clear)
        self.copy_button = QPushButton(icons.icon("copy", "signal"), " Copy all")
        self.copy_button.setObjectName("batch")
        self.copy_button.setToolTip("Copy all comments as one message · Ctrl+Shift+M")
        self.copy_button.clicked.connect(self._copy)
        row.addWidget(self.clear_button)
        row.addWidget(self.copy_button)
        layout.addWidget(head)
        self.rows = []
        body = QWidget()
        column = QVBoxLayout(body)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        for index, remark in enumerate(remarks):
            entry = RemarkRow(remark)
            entry.picked.connect(lambda i=index: self._emit(self.picked, i))
            entry.deleted.connect(lambda i=index: self._emit(self.deleted, i))
            self.rows.append(entry)
            column.addWidget(entry)
        column.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(body)
        layout.addWidget(scroll, 1)
        self._body = body

    def _emit(self, signal, index: int):
        self.close()
        signal.emit(index)

    def _copy(self):
        self.close()
        self.copy_requested.emit()

    def _clear(self):
        self.close()
        self.clear_requested.emit()

    def open_at(self, area: QRect):
        width = 430
        height = sum(max(52, r.layout().heightForWidth(width - 20)) for r in self.rows) + 54
        self.place(area, QSize(width, min(height, 420)), width - area.width())
        self.show()
