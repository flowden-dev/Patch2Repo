"""Line icon set rendered from SVG at any size and tinted per state."""

from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QByteArray, QPoint, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QIconEngine, QPainter, QPen, QPixmap
from PySide6.QtSvg import QSvgRenderer

from .theme import C

_FILE = "M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z M14 3v5h5"
_FOLDER = "M3 7a2 2 0 0 1 2-2h4l2 2.5h8a2 2 0 0 1 2 2V17a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"
_CIRCLE = "M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18z"
_BUBBLE = "M5 4.5h14a1.5 1.5 0 0 1 1.5 1.5v9a1.5 1.5 0 0 1-1.5 1.5h-7L7.5 20v-3.5H5A1.5 1.5 0 0 1 3.5 15V6A1.5 1.5 0 0 1 5 4.5z"

PATHS: dict[str, tuple[str, ...]] = {
    "folder": (_FOLDER,),
    "folder-open": (
        "M4 19.5h14a1.6 1.6 0 0 0 1.55-1.2l1.7-6.4a1 1 0 0 0-.97-1.25H7.6a1.6 1.6 0 0 0-1.55 1.2z",
        "M4 19.5a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1h4.6l2 2.4H18a1 1 0 0 1 1 1v2.25",
    ),
    "folder-plus": (_FOLDER, "M12 10.5v5.5 M9.25 13.25h5.5"),
    "folder-search": (
        "M11 19H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2h4l2 2.5h8a2 2 0 0 1 2 2V11",
        "M17 13a3 3 0 1 0 0 6a3 3 0 1 0 0-6z M19.2 18.7 21.5 21",
    ),
    "patch": (_FILE, "M12 10.25v4.5 M9.75 12.5h4.5 M9.75 17.25h4.5"),
    "file": (_FILE,),
    "file-plus": (_FILE, "M12 11.25v5.5 M9.25 14h5.5"),
    "file-minus": (_FILE, "M9.25 14h5.5"),
    "file-edit": (_FILE, "M9 13h6 M9 16.5h3.5"),
    "file-move": (_FILE, "M8.75 14.5h6 M12.75 12.5l2 2-2 2"),
    "file-code": (_FILE, "M10.25 12.25 8.5 14.5l1.75 2.25 M13.75 12.25l1.75 2.25-1.75 2.25"),
    "copy": (
        "M9.5 9h9.5a1.5 1.5 0 0 1 1.5 1.5V20a1.5 1.5 0 0 1-1.5 1.5H9.5A1.5 1.5 0 0 1 8 20v-9.5A1.5 1.5 0 0 1 9.5 9z",
        "M5 15h-.5A1.5 1.5 0 0 1 3 13.5V4a1.5 1.5 0 0 1 1.5-1.5H14A1.5 1.5 0 0 1 15.5 4v.5",
    ),
    "sliders": (
        "M4 6.5h8 M17.5 6.5H20 M4 12h2.5 M11 12h9 M4 17.5h10 M18.5 17.5H20",
        "M14.75 4.25a2.25 2.25 0 1 0 0 4.5a2.25 2.25 0 1 0 0-4.5z",
        "M8.75 9.75a2.25 2.25 0 1 0 0 4.5a2.25 2.25 0 1 0 0-4.5z",
        "M16.25 15.25a2.25 2.25 0 1 0 0 4.5a2.25 2.25 0 1 0 0-4.5z",
    ),
    "keyboard": (
        "M4.5 6h15A1.5 1.5 0 0 1 21 7.5v9a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 16.5v-9A1.5 1.5 0 0 1 4.5 6z",
        "M7 10h.01 M10.33 10h.01 M13.67 10h.01 M17 10h.01 M8 14.25h8",
    ),
    "info": (_CIRCLE, "M12 11v5.5 M12 7.75h.01"),
    "repo": (
        "M5 5a2 2 0 0 1 2-2h12v15H7a2 2 0 0 0-2 2z",
        "M5 20a2 2 0 0 0 2 1h12v-3",
        "M9 7.5h6",
    ),
    "branch": (
        "M7 3.5a2 2 0 1 0 0 4a2 2 0 1 0 0-4z M7 16.5a2 2 0 1 0 0 4a2 2 0 1 0 0-4z",
        "M17 5.5a2 2 0 1 0 0 4a2 2 0 1 0 0-4z",
        "M7 7.5v9 M17 9.5c0 3.6-3.4 4.6-8.6 7.4",
    ),
    "scan": (
        "M12 3.5a8.5 8.5 0 1 0 8.5 8.5",
        "M12 8a4 4 0 1 0 4 4",
        "M12 12l7.25-7.25",
        "M12 11a1 1 0 1 0 0 2a1 1 0 1 0 0-2z",
    ),
    "shield-check": (
        "M12 3l7 2.75v5.75c0 4.3-2.9 7.7-7 9.5-4.1-1.8-7-5.2-7-9.5V5.75z",
        "M8.75 12.25 11 14.5l4.25-4.5",
    ),
    "minus": ("M5 12h14",),
    "plus": ("M12 5v14 M5 12h14",),
    "bolt": ("M13.25 2.5 4.75 13.5H11l-1.25 8 8.5-11H12z",),
    "chevron-up": ("M6 15l6-6 6 6",),
    "chevron-down": ("M6 9l6 6 6-6",),
    "chevron-left": ("M15 6l-6 6 6 6",),
    "chevron-right": ("M9 6l6 6-6 6",),
    "chevrons-down": ("M7 6.5l5 5 5-5 M7 12.5l5 5 5-5",),
    "chevrons-up": ("M7 17.5l5-5 5 5 M7 11.5l5-5 5 5",),
    "search": ("M10.5 4a6.5 6.5 0 1 0 0 13a6.5 6.5 0 1 0 0-13z", "M15.25 15.25 20.5 20.5"),
    "filter": ("M4 5h16l-6.25 7.25V18l-3.5 2v-7.75z",),
    "pilcrow": ("M13 4v16 M17 4v16 M19.5 4H9.75a4.5 4.5 0 0 0 0 9H13",),
    "markdown": (
        "M4.5 5.5h15A1.5 1.5 0 0 1 21 7v10a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 17V7a1.5 1.5 0 0 1 1.5-1.5z",
        "M6.5 15V9l2.75 3L12 9v6 M16.5 9v6 M14.5 13l2 2 2-2",
    ),
    "text": ("M5 7V4.5h14V7 M12 4.5v15 M9.25 19.5h5.5",),
    "code": ("M8.5 7.5 4 12l4.5 4.5 M15.5 7.5 20 12l-4.5 4.5 M13.5 5l-3 14",),
    "external": (
        "M14 4h6v6 M20 4l-8.5 8.5",
        "M18 13.5V19a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5.5",
    ),
    "lifebuoy": (
        _CIRCLE,
        "M12 8a4 4 0 1 0 0 8a4 4 0 1 0 0-8z",
        "M5.64 5.64l3.53 3.53 M14.83 14.83l3.53 3.53 M18.36 5.64l-3.53 3.53 M9.17 14.83l-3.53 3.53",
    ),
    "history": ("M3.75 12a8.25 8.25 0 1 0 2.4-5.85", "M3.5 4.5v4h4", "M12 7.75v4.5l3 1.75"),
    "commit": (
        "M12 8.25a3.75 3.75 0 1 0 0 7.5a3.75 3.75 0 1 0 0-7.5z",
        "M2.5 12h5.75 M15.75 12h5.75",
    ),
    "edit": ("M4 20h4L19.25 8.75a2.12 2.12 0 0 0-3-3L5 17z", "M14.5 7.5l2.5 2.5"),
    "save": ("M12 3.5v11.5 M7.5 10.5 12 15l4.5-4.5", "M4.5 19.5h15"),
    "undo": ("M9 14 4 9l5-5", "M4 9h10.5a5.5 5.5 0 0 1 0 11H11"),
    "play": ("M8 5.25v13.5L18.5 12z",),
    "terminal": (
        "M4.5 4.5h15A1.5 1.5 0 0 1 21 6v12a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 18V6a1.5 1.5 0 0 1 1.5-1.5z",
        "M7 9.5l3 2.5-3 2.5 M12.5 15h4.5",
    ),
    "columns": (
        "M4.5 4h15A1.5 1.5 0 0 1 21 5.5v13a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 18.5v-13A1.5 1.5 0 0 1 4.5 4z",
        "M12 4v16",
    ),
    "notes": (
        "M9 3.5h6v3H9z",
        "M15 5h2a1.5 1.5 0 0 1 1.5 1.5V19.5A1.5 1.5 0 0 1 17 21H7a1.5 1.5 0 0 1-1.5-1.5V6.5A1.5 1.5 0 0 1 7 5h2",
        "M9 11.25h6 M9 15h4",
    ),
    "check-circle": (_CIRCLE, "M8.5 12.25l2.4 2.4 4.6-4.9"),
    "alert": ("M12 3.75 21.25 19.5H2.75z", "M12 9.75v4.25 M12 16.75h.01"),
    "x-circle": (_CIRCLE, "M9 9l6 6 M15 9l-6 6"),
    "ring": ("M12 5a7 7 0 1 0 0 14a7 7 0 1 0 0-14z",),
    "eye": (
        "M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z",
        "M12 9.25a2.75 2.75 0 1 0 0 5.5a2.75 2.75 0 1 0 0-5.5z",
    ),
    "check": ("M5 12.5l4.5 4.5L19 7.5",),
    "trash": (
        "M4 7h16 M9.5 7V4.5h5V7",
        "M6.5 7l1 13h9l1-13",
        "M10 11v5.5 M14 11v5.5",
    ),
    "menu": ("M4 6.5h16 M4 12h16 M4 17.5h16",),
    "plug": ("M9 3v4.5 M15 3v4.5", "M6.5 7.5h11V11a5.5 5.5 0 0 1-11 0z", "M12 16.5V21"),
    "unplug": ("M9 3v4.5 M15 3v4.5", "M6.5 7.5h11V11a5.5 5.5 0 0 1-11 0z", "M3.5 3.5l17 17"),
    "layers": ("M12 3.5 3 8.5l9 5 9-5z", "M3 12.75l9 5 9-5", "M3 16.75l9 5 9-5"),
    "skip": ("M5.5 5.5 14 12l-8.5 6.5z", "M18 5.5v13"),
    "x": ("M6 6l12 12 M18 6 6 18",),
    "refresh": (
        "M20 11a8 8 0 0 0-14.6-4.5L4 8 M4 3.75V8h4.25",
        "M4 13a8 8 0 0 0 14.6 4.5L20 16 M20 20.25V16h-4.25",
    ),
    "target": (
        "M12 5a7 7 0 1 0 0 14a7 7 0 1 0 0-14z",
        "M12 2.5V6 M12 18v3.5 M2.5 12H6 M18 12h3.5",
        "M12 10.75a1.25 1.25 0 1 0 0 2.5a1.25 1.25 0 1 0 0-2.5z",
    ),
    "link": (
        "M10 14a4 4 0 0 0 5.66 0l3-3a4 4 0 0 0-5.66-5.66l-1 1",
        "M14 10a4 4 0 0 0-5.66 0l-3 3a4 4 0 0 0 5.66 5.66l1-1",
    ),
    "hash": ("M5 9h15 M4 15h15 M10 3.5 8 20.5 M16 3.5l-2 17",),
    "power": ("M12 3v8", "M6.6 6.6a7.75 7.75 0 1 0 10.8 0"),
    "upload": (
        "M12 15.5V4.5 M7.5 9 12 4.5 16.5 9",
        "M4.5 15v3a1.5 1.5 0 0 0 1.5 1.5h12a1.5 1.5 0 0 0 1.5-1.5v-3",
    ),
    "archive": (
        "M3.5 4.5h17v4h-17z",
        "M5 8.5v10a1.5 1.5 0 0 0 1.5 1.5h11a1.5 1.5 0 0 0 1.5-1.5v-10",
        "M10 12.5h4",
    ),
    "stack": ("M7 4.5h12v12", "M4.5 7h12v12.5h-12z"),
    "braces": (
        "M9 4H8a2 2 0 0 0-2 2v3.5A2.5 2.5 0 0 1 3.5 12 2.5 2.5 0 0 1 6 14.5V18a2 2 0 0 0 2 2h1",
        "M15 4h1a2 2 0 0 1 2 2v3.5a2.5 2.5 0 0 0 2.5 2.5 2.5 2.5 0 0 0-2.5 2.5V18a2 2 0 0 1-2 2h-1",
    ),
    "declaration": (
        "M8 4H7a2 2 0 0 0-2 2v3.5A2.5 2.5 0 0 1 2.5 12 2.5 2.5 0 0 1 5 14.5V18a2 2 0 0 0 2 2h1",
        "M11 12h9.5 M16.5 8l4 4-4 4",
    ),
    "references": (
        "M4 6h11 M4 11h5 M4 16h4",
        "M15 10.5a4 4 0 1 0 0 8a4 4 0 1 0 0-8z M18 17.5l3 3",
    ),
    "comment": (_BUBBLE,),
    "comment-plus": (_BUBBLE, "M12 7.75v5.5 M9.25 10.5h5.5"),
    "comments": (
        "M4 3.5h9.5A1.5 1.5 0 0 1 15 5v5.5a1.5 1.5 0 0 1-1.5 1.5H8.5L5 14.75V12H4a1.5 1.5 0 0 1-1.5-1.5V5A1.5 1.5 0 0 1 4 3.5z",
        "M18 8.5h2A1.5 1.5 0 0 1 21.5 10v6a1.5 1.5 0 0 1-1.5 1.5h-1V20.5L15.5 17.5H11.5A1.5 1.5 0 0 1 10 16v-1",
    ),
    "comment-off": (
        "M8 4.5h11A1.5 1.5 0 0 1 20.5 6v9c0 .4-.15.75-.4 1 M16.5 16.5H12L7.5 20v-3.5H5A1.5 1.5 0 0 1 3.5 15V6c0-.45.2-.85.5-1.1",
        "M3 3l18 18",
    ),
    "function": ("M16 4.6c-2.6-1.1-4.1.3-4.6 3L9.6 16.4c-.5 2.7-2 4.1-4.6 3", "M7.5 10.5h7.5"),
    "class": (
        "M12 3l7.75 4.4v9.2L12 21l-7.75-4.4V7.4z",
        "M4.5 7.6 12 11.9l7.5-4.3 M12 11.9v8.8",
    ),
    "variable": ("M7.5 5H5v14h2.5 M16.5 5H19v14h-2.5", "M9.75 9.5l4.5 5 M14.25 9.5l-4.5 5"),
    "enum": ("M9 6.5h11 M9 12h11 M9 17.5h11", "M4.5 6.5h.01 M4.5 12h.01 M4.5 17.5h.01"),
    "agent": (
        "M11 4l1.9 5.1L18 11l-5.1 1.9L11 18l-1.9-5.1L4 11l5.1-1.9z",
        "M18.75 15.75v4.5 M16.5 18h4.5 M18.75 3v3 M17.25 4.5h3",
    ),
    "todo": (
        "M3.75 6.25 5.25 7.75 8 4.75 M3.75 12.25l1.5 1.5 2.75-3 M3.75 18.25l1.5 1.5 2.75-3",
        "M11.5 6.25h9 M11.5 12.25h9 M11.5 18.25h9",
    ),
    "arrow-right": ("M4.5 12h15 M13.5 6l6 6-6 6",),
    "arrow-left": ("M19.5 12h-15 M10.5 6l-6 6 6 6",),
    "clipboard": (
        "M9 3.5h6v3H9z",
        "M15 5h2a1.5 1.5 0 0 1 1.5 1.5v13A1.5 1.5 0 0 1 17 21H7a1.5 1.5 0 0 1-1.5-1.5v-13A1.5 1.5 0 0 1 7 5h2",
    ),
    "dot": ("M12 9.5a2.5 2.5 0 1 0 0 5a2.5 2.5 0 1 0 0-5z",),
}

TONES = {
    "dim": C.DIM,
    "faint": C.FAINT,
    "text": C.TEXT,
    "signal": C.SIGNAL,
    "amber": C.AMBER,
    "added": C.ADDED,
    "removed": C.REMOVED,
    "ok": C.ADDED,
    "warn": C.AMBER,
    "error": C.REMOVED,
    "void": C.VOID,
}


@lru_cache(maxsize=512)
def svg(name: str, color: str, width: float = 1.75) -> bytes:
    paths = "".join(f'<path d="{d}"/>' for d in PATHS[name])
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        f'stroke="{color}" stroke-width="{width}" stroke-linecap="round" '
        f'stroke-linejoin="round">{paths}</svg>'
    ).encode()


@lru_cache(maxsize=512)
def _renderer(name: str, color: str) -> QSvgRenderer:
    return QSvgRenderer(QByteArray(svg(name, color)))


class _Engine(QIconEngine):
    def __init__(self, name: str, color: str, active: str | None):
        super().__init__()
        self.name, self.color, self.active = name, color, active

    def _color(self, mode, state) -> str:
        if mode == QIcon.Mode.Disabled:
            return C.FAINT
        if mode in (QIcon.Mode.Active, QIcon.Mode.Selected) and self.active:
            return self.active
        return self.color

    def paint(self, painter, rect, mode, state):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        _renderer(self.name, self._color(mode, state)).render(painter, QRectF(rect))
        painter.restore()

    def scaledPixmap(self, size, mode, state, scale):
        device = QSize(max(1, round(size.width() * scale)), max(1, round(size.height() * scale)))
        pixmap = QPixmap(device)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        self.paint(painter, QRect(QPoint(), device), mode, state)
        painter.end()
        pixmap.setDevicePixelRatio(scale)
        return pixmap

    def pixmap(self, size, mode, state):
        return self.scaledPixmap(size, mode, state, 1.0)

    def clone(self):
        return _Engine(self.name, self.color, self.active)

    def key(self):
        return "patch2repo-svg"


def icon(name: str, tone: str = "dim", active: str | None = "text") -> QIcon:
    """Return a crisp icon; tones map to palette roles, not arbitrary colors."""
    color = TONES.get(tone, tone)
    return QIcon(_Engine(name, color, TONES.get(active, active) if active else None))


def pixmap(name: str, tone: str = "dim", size: int = 16, scale: float = 1.0) -> QPixmap:
    return _Engine(name, TONES.get(tone, tone), None).scaledPixmap(
        QSize(size, size), QIcon.Mode.Normal, QIcon.State.Off, scale
    )


SPINNER_FRAMES = 24


@lru_cache(maxsize=16)
def spinner(tone: str = "signal", size: int = 16, scale: float = 1.0) -> tuple[QPixmap, ...]:
    """One turn of a working ring: a faint circle with a bright arc running around it."""
    frames = []
    width = size / 8
    area = QRectF(width, width, size - 2 * width, size - 2 * width)
    for i in range(SPINNER_FRAMES):
        frame = QPixmap(round(size * scale), round(size * scale))
        frame.setDevicePixelRatio(scale)
        frame.fill(Qt.GlobalColor.transparent)
        painter = QPainter(frame)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = QColor(TONES.get(tone, tone))
        faint = QColor(color)
        faint.setAlpha(60)
        painter.setPen(QPen(faint, width))
        painter.drawEllipse(area)
        painter.setPen(QPen(color, width, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawArc(area, round((90 - i * 360 / SPINNER_FRAMES) * 16), -110 * 16)
        painter.end()
        frames.append(frame)
    return tuple(frames)


def spinner_icon(frame: int, tone: str = "signal", size: int = 16, scale: float = 1.0) -> QIcon:
    image = spinner(tone, size, scale)[frame % SPINNER_FRAMES]
    result = QIcon(image)
    # the button is disabled while it works, and its spinner must not turn gray
    result.addPixmap(image, QIcon.Mode.Disabled)
    return result
