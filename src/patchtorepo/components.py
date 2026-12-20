"""Reusable widgets for the main window."""

from __future__ import annotations

import html
import re
from pathlib import PurePosixPath

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionComboBox,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from . import icons
from .theme import MONO_FAMILY, RESOURCES, C

ROLE_INDEX = Qt.ItemDataRole.UserRole
ROLE_INFO = Qt.ItemDataRole.UserRole + 1
ROLE_STATUS = Qt.ItemDataRole.UserRole + 2
ROLE_BRANCH = Qt.ItemDataRole.UserRole + 3
ROLE_LABEL = Qt.ItemDataRole.UserRole + 4

STATUS_COLORS = {
    "ready": C.ADDED,
    "applied": C.AMBER,
    "conflict": C.REMOVED,
    "ambiguous": C.AMBER,
    "blocked": C.FAINT,
    "failed": C.REMOVED,
}
STATUS_WORDS = {
    "ready": "fits",
    "applied": "already applied",
    "conflict": "does not fit",
    "ambiguous": "ambiguous",
    "blocked": "unavailable",
    "failed": "check failed",
}

_TAGS = (
    ((".c", ".cc", ".cpp", ".cxx", ".c++", ".ixx", ".cppm", ".mm", ".m"), "C++", "#5ea7ff"),
    ((".h", ".hh", ".hpp", ".hxx", ".inl", ".ipp", ".tpp", ".tcc"), "H", "#b392f0"),
    ((".py", ".pyw", ".pyi", ".pyx", ".pxd"), "PY", "#ffd166"),
    ((".cs",), "C#", "#9b8bff"),
    ((".cmake",), "CMK", "#4fd1c5"),
    ((".sln", ".slnx", ".vcxproj", ".filters", ".props", ".targets", ".csproj"), "VS", "#a98bff"),
    ((".asm", ".s", ".inc", ".nasm", ".masm"), "ASM", "#ff9e64"),
    ((".au3",), "AU3", "#4fd1c5"),
    ((".hlsl", ".glsl", ".fx", ".shader", ".vert", ".frag"), "GPU", "#ff8fa8"),
    ((".bat", ".cmd", ".ps1", ".psm1", ".sh"), "SH", "#3ddc97"),
    ((".js", ".ts", ".tsx", ".jsx", ".html", ".css", ".scss"), "WEB", "#ff8fa8"),
    ((".rc", ".def", ".ico", ".png", ".jpg", ".jpeg", ".bmp", ".svg", ".ttf"), "RES", "#e9c46a"),
    ((".md", ".rst", ".txt", ".adoc"), "DOC", C.DIM),
    (
        (".json", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".xml", ".editorconfig", ".lock"),
        "CFG",
        C.DIM,
    ),
)
_NAMED = {
    "cmakelists.txt": ("CMK", "#4fd1c5"),
    ".gitignore": ("GIT", C.DIM),
    ".gitattributes": ("GIT", C.DIM),
    ".gitmodules": ("GIT", C.DIM),
    "makefile": ("MK", "#4fd1c5"),
    "dockerfile": ("DCK", "#5ea7ff"),
}


def file_tag(path: str, binary: bool = False) -> tuple[str, str]:
    name = PurePosixPath(path).name.casefold()
    if name in _NAMED:
        return _NAMED[name]
    suffix = PurePosixPath(name).suffix
    for suffixes, label, color in _TAGS:
        if suffix in suffixes:
            return label, color
    if binary:
        return "BIN", C.FAINT
    return (suffix[1:4].upper() or "—"), C.FAINT


def mono(size: float, bold: bool = False) -> QFont:
    font = QFont(MONO_FAMILY)
    font.setStyleHint(QFont.StyleHint.Monospace)
    font.setPointSizeF(size)
    font.setBold(bold)
    return font


def rule() -> QFrame:
    line = QFrame()
    line.setObjectName("rule")
    line.setFrameShape(QFrame.Shape.NoFrame)
    return line


def icon_label(name: str, tone: str = "dim", size: int = 16) -> QLabel:
    label = QLabel()
    label.setPixmap(icons.pixmap(name, tone, size, label.devicePixelRatioF()))
    label.setFixedSize(size, size)
    return label


def inline_code(text: str) -> str:
    """Escape report text and render `code` spans in the monospace font."""
    parts = re.split(r"`([^`]*)`", text)
    out = []
    for i, part in enumerate(parts):
        escaped = html.escape(part)
        if i % 2:
            out.append(
                f"<span style=\"font-family:'{MONO_FAMILY}'; color:{C.SIGNAL};\">{escaped}</span>"
            )
        else:
            out.append(escaped)
    return "".join(out).replace("\n", "<br>")


class SearchField(QLineEdit):
    """Line edit with a centered leading icon."""

    def __init__(self, icon_name: str, placeholder: str, parent=None):
        super().__init__(parent)
        self.setObjectName("search")
        self.setPlaceholderText(placeholder)
        self.setClearButtonEnabled(True)
        self.setTextMargins(24, 0, 0, 0)
        self._icon = icons.icon(icon_name)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        size = 14
        self._icon.paint(painter, QRect(10, (self.height() - size) // 2, size, size))


class StatusBanner(QFrame):
    """One-line terminal-style status: [TAG] message."""

    TAGS = {"info": "info", "ok": "done", "warn": "note", "error": "fail", "busy": "work"}
    ICONS = {
        "info": ("terminal", "signal"),
        "ok": ("check-circle", "ok"),
        "warn": ("alert", "warn"),
        "error": ("x-circle", "error"),
        "busy": ("scan", "signal"),
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("status")
        self.setProperty("tone", "info")
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 7, 10, 7)
        row.setSpacing(8)
        self.icon = QLabel()
        self.icon.setFixedSize(16, 16)
        self.tag = QLabel()
        self.tag.setObjectName("statusTag")
        self.label = QLabel()
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.label.setWordWrap(True)
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        row.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(self.tag, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(self.label, 1)
        self.tone = ""
        self.set("Starting…", "busy")

    def set(self, text: str, tone: str = "info"):
        if tone != self.tone:
            self.tone = tone
            self.setProperty("tone", "info" if tone == "busy" else tone)
            name, color = self.ICONS[tone]
            self.icon.setPixmap(icons.pixmap(name, color, 16, self.devicePixelRatioF()))
            self.tag.setText(self.TAGS[tone])
            self.style().unpolish(self)
            self.style().polish(self)
            for child in (self.tag, self.label):
                self.style().unpolish(child)
                self.style().polish(child)
        self.label.setText(text)


class ScanStrip(QWidget):
    """A row of indicator cells, one per scanned repository."""

    picked = Signal(str)
    CELL, GAP = 9, 3

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cells: list[tuple[str, str, str, str]] = []
        self.selected = ""
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("Repository scan results")
        self.hide()

    def set_results(self, cells: list[tuple[str, str, str, str]], selected: str = ""):
        """cells: (path, name, status, reason)."""
        self.cells = cells[:50]
        self.selected = selected
        self.setVisible(bool(cells))
        self.updateGeometry()
        fits = sum(c[2] == "ready" for c in self.cells)
        self.setToolTip(f"{len(self.cells)} repositories scanned, {fits} fit this patch")
        self.update()

    def set_selected(self, path: str):
        self.selected = path
        self.update()

    def sizeHint(self):
        columns = min(len(self.cells), 25)
        rows = 1 if len(self.cells) <= 25 else 2
        return QSize(columns * (self.CELL + self.GAP) + 4, rows * (self.CELL + self.GAP) + 6)

    def _rect(self, i: int) -> QRect:
        row, column = divmod(i, 25)
        rows = 1 if len(self.cells) <= 25 else 2
        top = (self.height() - rows * (self.CELL + self.GAP) + self.GAP) // 2
        return QRect(
            2 + column * (self.CELL + self.GAP),
            top + row * (self.CELL + self.GAP),
            self.CELL,
            self.CELL,
        )

    def _at(self, point: QPoint) -> int:
        for i in range(len(self.cells)):
            if self._rect(i).adjusted(-2, -2, 2, 2).contains(point):
                return i
        return -1

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for i, (path, _name, status, _reason) in enumerate(self.cells):
            rect = QRectF(self._rect(i))
            color = QColor(STATUS_COLORS.get(status, C.FAINT))
            if status == "blocked":
                painter.setPen(QPen(color, 1))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(rect.adjusted(0.5, 0.5, -0.5, -0.5), 2, 2)
            else:
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(color)
                painter.drawRoundedRect(rect, 2, 2)
            if path == self.selected:
                painter.setPen(QPen(QColor(C.SIGNAL), 1.5))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRoundedRect(rect.adjusted(-2, -2, 2, 2), 3, 3)

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            i = self._at(event.pos())
            if i >= 0:
                path, name, status, reason = self.cells[i]
                detail = reason.splitlines()[0] if reason else ""
                text = f"{name}: {STATUS_WORDS.get(status, status)}\n{path}"
                if detail and status != "ready":
                    text += f"\n{detail[:160]}"
                QToolTip.showText(event.globalPos(), text, self)
                return True
        return super().event(event)

    def mousePressEvent(self, event):
        i = self._at(event.position().toPoint())
        if i >= 0 and event.button() == Qt.MouseButton.LeftButton:
            self.picked.emit(self.cells[i][0])
        super().mousePressEvent(event)


def _repo_parts(index) -> tuple[str, str, str, str]:
    path = index.data(ROLE_LABEL) or index.data(ROLE_INDEX) or ""
    status = index.data(ROLE_STATUS) or ""
    branch = index.data(ROLE_BRANCH) or ""
    name = PurePosixPath(path.replace("\\", "/")).name or path
    return path, name, status, branch


def _paint_repo(painter: QPainter, rect: QRect, parts):
    path, name, status, branch = parts
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    x = rect.left() + 8
    middle = rect.center().y()
    led = QColor(STATUS_COLORS.get(status, C.LINE_STRONG))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(led)
    painter.drawEllipse(QRectF(x, middle - 3.5, 7, 7))
    x += 16
    bold = mono(9.5, True)
    painter.setFont(bold)
    painter.setPen(QColor(C.TEXT))
    metrics = QFontMetrics(bold)
    room = rect.right() - x - 8
    shown = metrics.elidedText(name, Qt.TextElideMode.ElideRight, max(40, room // 2))
    painter.drawText(
        QRect(x, rect.top(), room, rect.height()), Qt.AlignmentFlag.AlignVCenter, shown
    )
    x += metrics.horizontalAdvance(shown) + 12
    regular = mono(8.5)
    small = QFontMetrics(regular)
    painter.setFont(regular)
    if branch:
        icons.icon("branch", "dim").paint(painter, QRect(x, middle - 7, 14, 14))
        x += 17
        label = small.elidedText(branch, Qt.TextElideMode.ElideRight, 160)
        painter.setPen(QColor(C.SIGNAL if status == "ready" else C.DIM))
        painter.drawText(
            QRect(x, rect.top(), 170, rect.height()), Qt.AlignmentFlag.AlignVCenter, label
        )
        x += small.horizontalAdvance(label) + 12
    if status and status != "ready":
        word = STATUS_WORDS.get(status, status)
        painter.setPen(QColor(STATUS_COLORS.get(status, C.DIM)))
        painter.drawText(
            QRect(x, rect.top(), 140, rect.height()), Qt.AlignmentFlag.AlignVCenter, word
        )
        x += small.horizontalAdvance(word) + 12
    room = rect.right() - x - 6
    if room > 40:
        painter.setPen(QColor(C.FAINT))
        painter.drawText(
            QRect(x, rect.top(), room, rect.height()),
            Qt.AlignmentFlag.AlignVCenter,
            small.elidedText(path, Qt.TextElideMode.ElideMiddle, room),
        )
    painter.restore()


class RepoDelegate(QStyledItemDelegate):
    def paint(self, painter, option, index):
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        if selected or hovered:
            painter.fillRect(option.rect, QColor(C.HOVER))
        _paint_repo(painter, option.rect, _repo_parts(index))

    def sizeHint(self, option, index):
        return QSize(420, 30)


class RepoCombo(QComboBox):
    """Repository picker that shows status, name, branch and path at a glance."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("repos")
        self.setItemDelegate(RepoDelegate(self))
        self.view().setMouseTracking(True)

    def paintEvent(self, event):
        painter = QPainter(self)
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        option.currentText = ""
        self.style().drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option, painter, self)
        area = self.style().subControlRect(
            QStyle.ComplexControl.CC_ComboBox,
            option,
            QStyle.SubControl.SC_ComboBoxEditField,
            self,
        )
        if self.currentIndex() < 0:
            painter.setPen(QColor(C.FAINT))
            painter.drawText(
                area.adjusted(8, 0, 0, 0),
                Qt.AlignmentFlag.AlignVCenter,
                self.placeholderText() or "Select a repository",
            )
            return
        model = self.model()
        _paint_repo(
            painter, area.adjusted(-4, 0, 0, 0), _repo_parts(model.index(self.currentIndex(), 0))
        )


class FileDelegate(QStyledItemDelegate):
    """File checklist row: review state, language tag, name, folder and change kind."""

    STATE_ICONS = {
        "reviewed": ("check-circle", "ok"),
        "seen": ("eye", "signal"),
        "new": ("ring", "dim"),
    }
    KIND_COLORS = {
        "Added": C.ADDED,
        "Deleted": C.REMOVED,
        "Renamed": C.AMBER,
        "Copied": C.AMBER,
        "Modified": C.SIGNAL,
    }
    STATE_WIDTH = 30

    def paint(self, painter, option, index):
        info = index.data(ROLE_INFO)
        if not info:
            return super().paint(painter, option, index)
        name, folder, kind, tag, tag_color, state = info
        rect = option.rect
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        if selected:
            painter.fillRect(rect, QColor(C.HOVER))
            painter.fillRect(QRect(rect.left(), rect.top(), 2, rect.height()), QColor(C.SIGNAL))
        elif option.state & QStyle.StateFlag.State_MouseOver:
            painter.fillRect(rect, QColor(C.RAISED))
        icon_name, tone = self.STATE_ICONS.get(state, self.STATE_ICONS["new"])
        icons.icon(icon_name, tone).paint(
            painter, QRect(rect.left() + 9, rect.center().y() - 7, 14, 14)
        )
        tag_font = mono(7, True)
        painter.setFont(tag_font)
        tag_rect = QRectF(rect.left() + self.STATE_WIDTH + 2, rect.center().y() - 8, 30, 16)
        color = QColor(tag_color)
        fill = QColor(color)
        fill.setAlpha(38)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawRoundedRect(tag_rect, 3, 3)
        painter.setPen(color)
        painter.drawText(tag_rect, Qt.AlignmentFlag.AlignCenter, tag)
        left = int(tag_rect.right()) + 9
        kind_width = 16
        width = rect.right() - left - kind_width - 6
        name_font = mono(9.25, selected)
        painter.setFont(name_font)
        metrics = QFontMetrics(name_font)
        top = rect.top() + (6 if folder else 0)
        height = metrics.height() if folder else rect.height()
        painter.setPen(QColor(C.TEXT if state != "reviewed" or selected else C.DIM))
        painter.drawText(
            QRect(left, top, width, height),
            Qt.AlignmentFlag.AlignVCenter,
            metrics.elidedText(name, Qt.TextElideMode.ElideMiddle, width),
        )
        if folder:
            small = mono(7.75)
            painter.setFont(small)
            painter.setPen(QColor(C.FAINT))
            painter.drawText(
                QRect(left, top + metrics.height(), width, QFontMetrics(small).height()),
                Qt.AlignmentFlag.AlignVCenter,
                QFontMetrics(small).elidedText(folder, Qt.TextElideMode.ElideLeft, width),
            )
        painter.setFont(mono(8, True))
        painter.setPen(QColor(self.KIND_COLORS.get(kind, C.DIM)))
        painter.drawText(
            QRect(rect.right() - kind_width - 4, rect.top(), kind_width, rect.height()),
            Qt.AlignmentFlag.AlignCenter,
            kind[:1],
        )
        painter.restore()

    def sizeHint(self, option, index):
        info = index.data(ROLE_INFO)
        return QSize(200, 44 if info and info[1] else 34)

    @classmethod
    def state_hit(cls, rect: QRect, point: QPoint) -> bool:
        return rect.left() <= point.x() <= rect.left() + cls.STATE_WIDTH


class ReviewMeter(QWidget):
    """Segmented progress: one segment per file, lit when reviewed."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.total = 0
        self.done = 0
        self.setFixedHeight(4)

    def set_progress(self, done: int, total: int):
        self.done, self.total = done, total
        self.update()

    def paintEvent(self, event):
        if not self.total:
            return
        painter = QPainter(self)
        width = self.width()
        segments = min(self.total, max(1, width // 6))
        gap = 2 if segments > 1 else 0
        size = (width - gap * (segments - 1)) / segments
        lit = round(self.done * segments / self.total)
        for i in range(segments):
            color = C.ADDED if self.done == self.total else C.SIGNAL
            painter.fillRect(
                QRectF(i * (size + gap), 0, size, self.height()),
                QColor(color if i < lit else C.LINE_STRONG),
            )


class DropOverlay(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hide()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        fill = QColor(C.VOID)
        fill.setAlpha(215)
        painter.fillRect(self.rect(), fill)
        frame = QRectF(self.rect()).adjusted(18, 18, -18, -18)
        pen = QPen(QColor(C.SIGNAL), 2, Qt.PenStyle.DashLine)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRoundedRect(frame, 10, 10)
        center = self.rect().center()
        icons.icon("patch", "signal").paint(
            painter, QRect(center.x() - 28, center.y() - 70, 56, 56)
        )
        painter.setFont(mono(13, True))
        painter.setPen(QColor(C.TEXT))
        painter.drawText(
            QRect(0, center.y() - 4, self.width(), 30),
            Qt.AlignmentFlag.AlignCenter,
            "Drop to review",
        )


class EmptyState(QWidget):
    open_requested = Signal()
    add_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        outer = QVBoxLayout(self)
        outer.addStretch(3)
        column = QVBoxLayout()
        column.setSpacing(10)
        logo = QLabel()
        logo.setPixmap(app_pixmap(88, self.devicePixelRatioF()))
        logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title = QLabel("Drop a patch to start reviewing")
        title.setObjectName("bigTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint = QLabel(
            "Right-click a .patch, .diff or .mpatch file in Explorer and choose\n"
            "Review and apply patch, or open one here."
        )
        hint.setObjectName("dim")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        buttons = QHBoxLayout()
        buttons.addStretch()
        self.open_button = QPushButton(icons.icon("folder-open", "void"), "  Open patch")
        self.open_button.setObjectName("primary")
        self.open_button.setToolTip("Open patch · Ctrl+O")
        self.open_button.clicked.connect(self.open_requested)
        self.add_button = QPushButton(icons.icon("folder-plus"), "  Add repository")
        self.add_button.clicked.connect(self.add_requested)
        buttons.addWidget(self.open_button)
        buttons.addWidget(self.add_button)
        buttons.addStretch()
        self.facts = QLabel()
        self.facts.setObjectName("faint")
        self.facts.setAlignment(Qt.AlignmentFlag.AlignCenter)
        keys = QHBoxLayout()
        keys.setSpacing(6)
        keys.addStretch()
        for key, text in (("F8", "next change"), ("Ctrl+Enter", "apply"), ("F1", "all shortcuts")):
            cap = QLabel(key)
            cap.setObjectName("keycap")
            label = QLabel(text)
            label.setObjectName("dim")
            keys.addWidget(cap)
            keys.addWidget(label)
            keys.addSpacing(10)
        keys.addStretch()
        column.addWidget(logo)
        column.addSpacing(6)
        column.addWidget(title)
        column.addWidget(hint)
        column.addSpacing(10)
        column.addLayout(buttons)
        column.addSpacing(18)
        column.addLayout(keys)
        column.addSpacing(8)
        column.addWidget(self.facts)
        outer.addLayout(column)
        outer.addStretch(4)


def app_pixmap(size: int, scale: float = 1.0):
    from PySide6.QtGui import QIcon

    return QIcon(str(RESOURCES / "app.svg")).pixmap(QSize(size, size), scale)


class Card(QFrame):
    def __init__(self, title: str, icon_name: str, tone: str = "dim", parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)
        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(icon_label(icon_name, tone))
        label = QLabel(title)
        label.setObjectName("cardTitle")
        head.addWidget(label)
        head.addStretch()
        self.head = head
        layout.addLayout(head)
        self.body = layout


def rich(text: str, object_name: str = "") -> QLabel:
    label = QLabel(inline_code(text))
    label.setTextFormat(Qt.TextFormat.RichText)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    label.setOpenExternalLinks(False)
    if object_name:
        label.setObjectName(object_name)
    return label


def copy_button(text: str, label: str = "Copy") -> QPushButton:
    button = QPushButton(icons.icon("copy"), f" {label}")
    button.setObjectName("ghost")
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.clicked.connect(lambda: QApplication.clipboard().setText(text))
    return button


class NotesView(QScrollArea):
    """Shows the delivery report or format-patch message that came with a patch."""

    copy_commit = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.show_notes(None)

    def show_notes(self, notes):
        page = QWidget()
        page.setObjectName("notesPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(18, 16, 18, 18)
        layout.setSpacing(12)
        if not notes or not (notes.title or notes.commit or notes.summary or notes.todo):
            box = Card("No notes for this patch", "notes")
            box.body.addWidget(
                rich(
                    "When the patch sits next to a delivery report (`__README.html`), its summary, "
                    "to-do list, checks and commit message appear here. Patches created with "
                    "`git format-patch` show their commit message."
                )
            )
            for warning in notes.warnings if notes else ():
                box.body.addWidget(rich(warning, "dim"))
            layout.addWidget(box)
            layout.addStretch()
            self.setWidget(page)
            return
        head = QHBoxLayout()
        head.setSpacing(10)
        state_tone = {"done": "ok", "incomplete": "warn", "blocked": "error"}.get(
            notes.state, "dim"
        )
        state_icon = {"ok": "check-circle", "warn": "alert", "error": "x-circle"}.get(
            state_tone, "notes"
        )
        head.addWidget(icon_label(state_icon, state_tone, 20))
        title = rich(notes.title or notes.subject, "bigTitle")
        head.addWidget(title, 1)
        source = QLabel(notes.source)
        source.setObjectName("faint")
        head.addWidget(source, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(head)
        if notes.state_note:
            layout.addWidget(rich(notes.state_note, "dim"))
        if notes.summary:
            card = Card("What changed", "file-edit", "signal")
            for item in notes.summary:
                text = f"`{item.label}` {item.text}" if item.label else item.text
                row = QHBoxLayout()
                row.addWidget(
                    icon_label("chevron-right", "signal", 14), 0, Qt.AlignmentFlag.AlignTop
                )
                row.addWidget(rich(text), 1)
                card.body.addLayout(row)
            layout.addWidget(card)
        if notes.todo:
            card = Card(
                "To do", "alert" if notes.required else "notes", "warn" if notes.required else "dim"
            )
            for item in notes.todo:
                row = QHBoxLayout()
                row.setSpacing(8)
                tone = {"required": "warn", "recommended": "signal"}.get(item.level, "dim")
                name = {"required": "alert", "recommended": "chevron-right"}.get(item.level, "info")
                row.addWidget(icon_label(name, tone, 14), 0, Qt.AlignmentFlag.AlignTop)
                column = QVBoxLayout()
                column.setSpacing(3)
                column.addWidget(rich(item.text))
                if item.detail:
                    column.addWidget(rich(item.detail, "dim"))
                if item.command:
                    command = QHBoxLayout()
                    code = QLabel(item.command)
                    code.setObjectName("mono")
                    code.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                    code.setStyleSheet(f"color: {C.SIGNAL};")
                    command.addWidget(code, 1)
                    command.addWidget(copy_button(item.command))
                    column.addLayout(command)
                row.addLayout(column, 1)
                card.body.addLayout(row)
            layout.addWidget(card)
        if notes.problems:
            card = Card("Issues", "alert", "warn")
            for item in notes.problems:
                words = {"open": "open", "limitation": "not verified", "fixed": "fixed"}
                tone = {"open": "error", "limitation": "warn", "fixed": "ok"}.get(item.level, "dim")
                row = QHBoxLayout()
                tag = QLabel(words.get(item.level, item.level))
                tag.setObjectName("statusTag")
                tag.setStyleSheet(f"color: {icons.TONES.get(tone, C.DIM)};")
                row.addWidget(tag, 0, Qt.AlignmentFlag.AlignTop)
                text = item.text + (f"\n{item.detail}" if item.detail else "")
                row.addWidget(rich(text), 1)
                card.body.addLayout(row)
            layout.addWidget(card)
        if notes.checks:
            passed = sum(c.level == "passed" for c in notes.checks)
            card = Card(f"Checks  {passed}/{len(notes.checks)} passed", "shield-check", "ok")
            for item in notes.checks:
                if item.level == "passed" and len(notes.checks) > 6:
                    continue
                tone = {"passed": "ok", "failed": "error"}.get(item.level, "warn")
                name = {"passed": "check", "failed": "x"}.get(item.level, "alert")
                row = QHBoxLayout()
                row.addWidget(icon_label(name, tone, 14), 0, Qt.AlignmentFlag.AlignTop)
                row.addWidget(rich(item.text + (f": {item.detail}" if item.detail else "")), 1)
                card.body.addLayout(row)
            layout.addWidget(card)
        if notes.commit:
            card = Card("Commit message", "commit", "signal")
            copy = QPushButton(icons.icon("copy", "signal"), " Copy")
            copy.setObjectName("ghost")
            copy.setToolTip("Copy commit message · Ctrl+Shift+C")
            copy.clicked.connect(self.copy_commit)
            card.head.addWidget(copy)
            box = QLabel(notes.commit)
            box.setObjectName("commitText")
            box.setTextFormat(Qt.TextFormat.PlainText)
            box.setWordWrap(True)
            box.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            card.body.addWidget(box)
            layout.addWidget(card)
        for warning in notes.warnings:
            layout.addWidget(rich(warning, "dim"))
        layout.addStretch()
        self.setWidget(page)
