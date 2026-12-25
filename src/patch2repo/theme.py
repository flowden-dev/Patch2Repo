"""Palette, bundled fonts, Qt style sheet and code syntax colors."""

from __future__ import annotations

import logging
from pathlib import Path

from pygments.style import Style
from pygments.token import (
    Comment,
    Error,
    Generic,
    Keyword,
    Name,
    Number,
    Operator,
    Punctuation,
    String,
    Token,
)

RESOURCES = Path(__file__).resolve().parent / "resources"


class C:
    """Color roles. Color carries meaning: cyan = focus/action, red/green = diff, amber = attention."""

    VOID = "#070a10"
    PANEL = "#0c111a"
    RAISED = "#121a27"
    HOVER = "#192336"
    LINE = "#1b2637"
    LINE_STRONG = "#2a3850"
    TEXT = "#d8e2f1"
    DIM = "#8a99b1"
    FAINT = "#56657d"
    SIGNAL = "#3fe0ff"
    SIGNAL_SOFT = "#0f2a36"
    SIGNAL_LINE = "#1f6478"
    AMBER = "#ffb547"
    AMBER_SOFT = "#2b2110"
    REMOVED = "#ff5f7e"
    REMOVED_SOFT = "#2a0f18"
    REMOVED_STRONG = "#5e1d2e"
    ADDED = "#3ddc97"
    ADDED_SOFT = "#0b2a1d"
    ADDED_STRONG = "#175a3b"
    CODE = "#080c13"
    GUTTER = "#0a0f17"
    GAP = "#1a2333"


UI_FAMILY = "Inter"
MONO_FAMILY = "JetBrains Mono NL"
UI_FALLBACK = ("Segoe UI Variable Text", "Segoe UI", "DejaVu Sans")
MONO_FALLBACK = ("JetBrains Mono", "Cascadia Mono", "Consolas", "DejaVu Sans Mono")
FONT_FILES = (
    "Inter-Regular.ttf",
    "Inter-SemiBold.ttf",
    "JetBrainsMonoNL-Regular.ttf",
    "JetBrainsMonoNL-Bold.ttf",
)


def load_fonts() -> tuple[str, str]:
    """Register the bundled fonts once; fall back to system fonts if a file is unusable."""
    from PySide6.QtGui import QFontDatabase

    families = set()
    for name in FONT_FILES:
        font_id = QFontDatabase.addApplicationFont(str(RESOURCES / "fonts" / name))
        if font_id < 0:
            logging.getLogger("patch2repo").warning("Font could not be loaded: %s", name)
            continue
        families.update(QFontDatabase.applicationFontFamilies(font_id))
    available = families | set(QFontDatabase.families())
    ui = next((f for f in (UI_FAMILY, *UI_FALLBACK) if f in available), UI_FAMILY)
    mono = next((f for f in (MONO_FAMILY, *MONO_FALLBACK) if f in available), MONO_FAMILY)
    return ui, mono


def code_family(preferred: str | None = None) -> str:
    from PySide6.QtGui import QFontDatabase

    available = set(QFontDatabase.families())
    for family in (preferred, MONO_FAMILY, *MONO_FALLBACK):
        if family and family in available:
            return family
    return MONO_FAMILY


def _asset(name: str) -> str:
    return (RESOURCES / name).as_posix()


def stylesheet(mono: str = MONO_FAMILY) -> str:
    m = f'"{mono}"'
    return f"""
QWidget {{ background: {C.VOID}; color: {C.TEXT}; selection-background-color: {C.SIGNAL_SOFT}; selection-color: {C.TEXT}; }}
QMainWindow, QDialog {{ background: {C.VOID}; }}
QLabel {{ background: transparent; }}

QWidget#header {{ background: {C.PANEL}; border-bottom: 1px solid {C.LINE}; }}
QWidget#strip, QWidget#compareBar {{ background: {C.VOID}; }}
QWidget#compareBar QLabel {{ background: transparent; }}
QWidget#sidebar {{ background: {C.PANEL}; }}
QWidget#placeholder {{ background: {C.CODE}; }}
QLabel#swatchOld {{ background: {C.REMOVED}; border-radius: 2px; }}
QLabel#swatchNew {{ background: {C.ADDED}; border-radius: 2px; }}
QWidget#dock {{ background: {C.PANEL}; border-top: 1px solid {C.LINE}; }}
QLabel#wordmark {{ font-family: {m}; font-size: 13pt; font-weight: 700; color: {C.TEXT}; }}
QLabel#version {{ font-family: {m}; font-size: 8pt; color: {C.DIM}; border: 1px solid {C.LINE_STRONG}; border-radius: 3px; padding: 1px 5px; }}
QLabel#patchName {{ font-family: {m}; font-size: 10.5pt; font-weight: 700; color: {C.TEXT}; }}
QLabel#warnNote {{ color: {C.AMBER}; }}
QLabel#patchLine {{ font-family: {m}; font-size: 9.5pt; color: {C.DIM}; }}
QLabel#patchMeta {{ font-family: {m}; font-size: 9pt; color: {C.DIM}; }}
QLabel#noteTitle {{ color: {C.DIM}; }}
QLabel#dim {{ color: {C.DIM}; }}
QLabel#faint {{ color: {C.FAINT}; }}
QLabel#mono {{ font-family: {m}; }}
QLabel#section {{ color: {C.DIM}; font-weight: 600; }}
QLabel#count {{ font-family: {m}; color: {C.DIM}; }}
QLabel#fileTitle {{ font-family: {m}; font-size: 10pt; font-weight: 700; padding: 2px 0; }}
QLabel#fileDir {{ font-family: {m}; font-size: 9pt; color: {C.DIM}; }}
QLabel#kindBadge {{ font-family: {m}; font-size: 8pt; font-weight: 700; border-radius: 3px; padding: 1px 6px; }}
QLabel#kindBadge[kind="Added"] {{ color: {C.ADDED}; background: {C.ADDED_SOFT}; }}
QLabel#kindBadge[kind="Deleted"] {{ color: {C.REMOVED}; background: {C.REMOVED_SOFT}; }}
QLabel#kindBadge[kind="Modified"] {{ color: {C.SIGNAL}; background: {C.SIGNAL_SOFT}; }}
QLabel#kindBadge[kind="Renamed"], QLabel#kindBadge[kind="Copied"] {{ color: {C.AMBER}; background: {C.AMBER_SOFT}; }}
QLabel#removedCount {{ font-family: {m}; font-weight: 700; color: {C.REMOVED}; background: {C.REMOVED_SOFT}; border-radius: 3px; padding: 2px 7px; }}
QLabel#removedCount[zero="true"], QLabel#addedCount[zero="true"] {{ color: {C.FAINT}; background: transparent; }}
QLabel#addedCount {{ font-family: {m}; font-weight: 700; color: {C.ADDED}; background: {C.ADDED_SOFT}; border-radius: 3px; padding: 2px 7px; }}
QLabel#changeCount {{ font-family: {m}; color: {C.TEXT}; padding: 0 4px; }}
QLabel#paneTitle {{ font-family: {m}; font-size: 8.5pt; color: {C.DIM}; padding: 6px 8px; }}
QWidget#paneHeader {{ background: {C.PANEL}; border-bottom: 1px solid {C.LINE}; }}
QWidget#paneSide {{ background: transparent; }}
QLabel#diffNote {{ font-family: {m}; font-size: 8.5pt; color: {C.FAINT}; background: {C.PANEL}; border-top: 1px solid {C.LINE}; padding: 5px 10px; }}

QFrame#status {{ border: 0; border-top: 1px solid {C.LINE}; background: {C.PANEL}; }}
QFrame#status[tone="busy"] {{ border-color: {C.SIGNAL_LINE}; background: {C.SIGNAL_SOFT}; }}
QFrame#status[tone="ok"] {{ border-color: #1d5a40; background: #0a1a14; }}
QFrame#status[tone="warn"] {{ border-color: #6a4c18; background: #1a140a; }}
QFrame#status[tone="error"] {{ border-color: #6b2033; background: #1c0b11; }}
QFrame#status QLabel {{ background: transparent; }}
QLabel#statusTag {{ font-family: {m}; font-size: 8.5pt; font-weight: 700; padding: 0 2px; }}
QFrame#status[tone="info"] QLabel#statusTag, QFrame#status[tone="busy"] QLabel#statusTag {{ color: {C.SIGNAL}; }}
QLabel#statusTime {{ font-family: {m}; font-size: 9pt; color: {C.SIGNAL}; }}
QFrame#status[tone="ok"] QLabel#statusTag {{ color: {C.ADDED}; }}
QFrame#status[tone="warn"] QLabel#statusTag {{ color: {C.AMBER}; }}
QFrame#status[tone="error"] QLabel#statusTag {{ color: {C.REMOVED}; }}

QPushButton, QToolButton {{ background: {C.RAISED}; color: {C.TEXT}; border: 1px solid {C.LINE}; border-radius: 4px; padding: 5px 11px; min-height: 18px; }}
QToolButton {{ padding: 5px 7px; }}
QToolButton[labelled="true"] {{ padding: 5px 3px 5px 9px; }}
QPushButton:hover, QToolButton:hover {{ background: {C.HOVER}; border-color: {C.LINE_STRONG}; }}
QPushButton:pressed, QToolButton:pressed {{ background: {C.PANEL}; }}
QPushButton:focus, QToolButton:focus {{ border-color: {C.SIGNAL_LINE}; }}
QPushButton:disabled, QToolButton:disabled {{ color: {C.FAINT}; background: {C.PANEL}; border-color: {C.LINE}; }}
QToolButton:checked {{ background: {C.SIGNAL_SOFT}; border-color: {C.SIGNAL_LINE}; color: {C.SIGNAL}; }}
QToolButton::menu-indicator {{ image: none; width: 0; }}
QToolButton#ghost, QPushButton#ghost {{ background: transparent; border-color: transparent; }}
QToolButton#ghost:hover, QPushButton#ghost:hover {{ background: {C.RAISED}; border-color: {C.LINE}; }}
QToolButton#ghost:checked {{ background: {C.SIGNAL_SOFT}; border-color: {C.SIGNAL_LINE}; }}
QToolButton#ghost:disabled, QPushButton#ghost:disabled {{ background: transparent; border-color: transparent; }}
QToolButton#stepNext {{ color: {C.SIGNAL}; background: {C.SIGNAL_SOFT}; border-color: {C.SIGNAL_LINE}; font-weight: 600; }}
QToolButton#stepNext:hover {{ background: #133746; }}
QToolButton#stepNext:pressed {{ background: {C.PANEL}; }}
QToolButton#stepNext:disabled {{ color: {C.FAINT}; background: {C.PANEL}; border-color: {C.LINE}; }}
QPushButton#updates {{ color: {C.DIM}; background: transparent; border-color: transparent; padding: 5px 9px; }}
QPushButton#updates:hover {{ background: {C.RAISED}; border-color: {C.LINE}; }}
QPushButton#updates[state="behind"], QPushButton#updates[state="diverged"] {{ color: {C.AMBER}; border-color: #6a4c18; background: {C.AMBER_SOFT}; font-weight: 600; }}
QPushButton#updates[state="behind"]:hover, QPushButton#updates[state="diverged"]:hover {{ background: #3a2c14; }}
QPushButton#primary {{ background: {C.SIGNAL}; color: {C.VOID}; border: 1px solid #8cefff; font-family: {m}; font-size: 10pt; font-weight: 700; padding: 8px 22px; }}
QPushButton#primary:hover {{ background: #7debff; }}
QPushButton#primary:pressed {{ background: #2bc4e2; }}
QPushButton#primary:focus {{ border: 1px solid #ffffff; }}
QPushButton#primary:disabled {{ background: #0d2029; color: #3d6676; border-color: #163846; }}
QPushButton#primary[state="working"]:disabled {{ background: {C.SIGNAL_SOFT}; color: {C.SIGNAL}; border-color: {C.SIGNAL_LINE}; }}
QPushButton#primary[state="applied"]:disabled, QPushButton#primary[state="done"]:disabled {{ background: {C.ADDED_SOFT}; color: {C.ADDED}; border-color: #1d5a40; }}
QToolButton#options {{ background: {C.RAISED}; border: 1px solid {C.LINE_STRONG}; padding: 8px 6px; }}
QToolButton#options:hover {{ border-color: {C.SIGNAL_LINE}; }}
QPushButton#batch {{ color: {C.SIGNAL}; border-color: {C.SIGNAL_LINE}; background: {C.SIGNAL_SOFT}; font-family: {m}; font-weight: 700; padding: 4px 10px; }}
QPushButton#batch:hover {{ background: #133746; }}
QPushButton#batch:disabled {{ color: {C.FAINT}; background: {C.PANEL}; border-color: {C.LINE}; }}

QLineEdit, QComboBox, QSpinBox, QFontComboBox {{ background: {C.RAISED}; color: {C.TEXT}; border: 1px solid {C.LINE}; border-radius: 4px; padding: 5px 7px; }}
QLineEdit:hover, QComboBox:hover, QSpinBox:hover {{ border-color: {C.LINE_STRONG}; }}
QLineEdit:focus, QComboBox:focus, QSpinBox:focus {{ border-color: {C.SIGNAL_LINE}; }}
QLineEdit:disabled, QComboBox:disabled {{ color: {C.FAINT}; background: {C.PANEL}; }}
QLineEdit:read-only {{ color: {C.DIM}; background: {C.PANEL}; }}
QLineEdit#search {{ font-family: {m}; padding: 0 6px; min-height: 28px; }}
QLineEdit#search[missing="true"] {{ border-color: {C.REMOVED}; }}
QLineEdit QToolButton {{ background: transparent; border: 0; padding: 0; min-height: 0; }}
QComboBox::drop-down {{ border: 0; width: 22px; }}
QComboBox::down-arrow {{ image: url("{_asset("chevron.svg")}"); width: 12px; height: 12px; }}
QComboBox QAbstractItemView {{ background: {C.PANEL}; border: 1px solid {C.LINE_STRONG}; selection-background-color: {C.HOVER}; outline: 0; padding: 4px; }}
QComboBox#repos {{ padding: 4px 8px; min-height: 26px; }}
QComboBox#repos[attention="true"] {{ border-color: {C.AMBER}; }}
QSpinBox::up-button, QSpinBox::down-button {{ width: 16px; border: 0; background: transparent; }}

QTreeWidget, QListWidget {{ background: {C.PANEL}; border: 1px solid {C.LINE}; border-radius: 4px; outline: 0; }}
QTreeWidget#files {{ border: 0; border-radius: 0; }}
QTreeWidget::item, QListWidget::item {{ border: 0; padding: 4px; }}
QTreeWidget::item:selected, QListWidget::item:selected {{ border: 0; padding: 4px; background: {C.HOVER}; color: {C.TEXT}; }}
QTreeWidget::item:hover, QListWidget::item:hover {{ border: 0; padding: 4px; background: {C.RAISED}; }}
QHeaderView::section {{ background: {C.PANEL}; color: {C.DIM}; border: 0; padding: 6px; }}

QPlainTextEdit, QTextEdit {{ background: {C.CODE}; color: {C.TEXT}; border: 0; selection-background-color: #1d4b5c; }}
QTextBrowser#formatted {{ font-family: "{UI_FAMILY}"; }}
QPlainTextEdit#source, QPlainTextEdit#log {{ font-family: {m}; }}
QLabel#commitText {{ font-family: {m}; background: {C.RAISED}; border: 1px solid {C.LINE}; border-radius: 4px; padding: 10px 12px; }}
QPlainTextEdit#commitEditor {{ font-family: {m}; background: {C.RAISED}; border: 1px solid {C.LINE}; border-radius: 4px; padding: 6px 8px; }}
QPlainTextEdit#commitEditor:focus {{ border-color: {C.SIGNAL_LINE}; }}
QPlainTextEdit#commitEditor[readOnly="true"] {{ color: {C.DIM}; }}
QWidget#commitPage {{ background: {C.CODE}; }}
QWidget#editBar {{ background: {C.AMBER_SOFT}; border-bottom: 1px solid #6a4c18; }}
QLabel#commitFiles {{ background: transparent; color: {C.TEXT}; }}
QLabel#commitProblem {{ border-radius: 4px; padding: 8px 10px; color: {C.AMBER}; background: {C.AMBER_SOFT}; border: 1px solid #6a4c18; }}
QLabel#commitProblem[tone="error"] {{ color: {C.REMOVED}; background: #1c0b11; border-color: #6b2033; }}

QTabWidget::pane {{ border: 0; border-top: 1px solid {C.LINE}; background: {C.CODE}; top: -1px; }}
QTabBar {{ qproperty-drawBase: 0; }}
QTabBar::tab {{ background: transparent; color: {C.DIM}; padding: 7px 14px 8px 10px; border: 0; border-bottom: 2px solid transparent; margin-right: 2px; }}
QTabBar::tab:selected {{ color: {C.TEXT}; border-bottom-color: {C.SIGNAL}; }}
QTabBar::tab:hover:!selected {{ color: {C.TEXT}; border-bottom-color: {C.LINE_STRONG}; }}
QTabBar::tab:disabled {{ color: {C.FAINT}; }}
QTabBar#patches {{ background: transparent; }}
QTabBar#patches::tab {{ font-family: {m}; font-size: 9pt; color: {C.DIM}; background: transparent; border: 1px solid transparent; border-bottom: 0; border-top-left-radius: 5px; border-top-right-radius: 5px; padding: 8px 8px 10px 10px; margin: 6px 2px 0 0; min-width: 60px; max-width: 260px; }}
QTabBar#patches::tab:selected {{ color: {C.TEXT}; background: {C.VOID}; border-color: {C.LINE}; border-top: 2px solid {C.SIGNAL}; }}
QTabBar#patches::tab:hover:!selected {{ color: {C.TEXT}; background: {C.RAISED}; }}
QTabBar#patches::close-button {{ image: url("{_asset("close.svg")}"); subcontrol-position: right; width: 12px; height: 12px; margin: 5px 0 0 4px; }}
QTabBar#patches::close-button:hover {{ background: {C.HOVER}; border-radius: 3px; }}
QTabBar#patches QToolButton {{ background: {C.PANEL}; border: 0; padding: 0 2px; }}

QSplitter::handle {{ background: {C.LINE}; }}
QSplitter::handle:horizontal {{ width: 1px; }}
QSplitter::handle:vertical {{ height: 1px; }}
QSplitter::handle:hover {{ background: {C.SIGNAL_LINE}; }}
QSplitter#gap::handle {{ background: transparent; margin: 4px 0; }}
QSplitter#gap::handle:hover {{ background: {C.SIGNAL_LINE}; }}

QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar::handle:vertical {{ background: {C.LINE_STRONG}; min-height: 30px; border-radius: 3px; margin: 2px; }}
QScrollBar:horizontal {{ background: {C.CODE}; height: 12px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: {C.LINE_STRONG}; min-width: 40px; border-radius: 3px; margin: 3px 2px; }}
QScrollBar::handle:hover {{ background: #3b4d6b; }}
QScrollBar::handle:pressed {{ background: {C.SIGNAL_LINE}; }}
QScrollBar#changeOverview:vertical {{ width: 22px; background: {C.GUTTER}; border-left: 1px solid {C.LINE}; }}
QScrollBar#changeOverview::handle:vertical {{ background: rgba(63, 224, 255, 26); border: 1px solid {C.SIGNAL_LINE}; border-radius: 2px; min-height: 30px; margin: 0; }}
QScrollBar#changeOverview::handle:vertical:hover {{ background: rgba(63, 224, 255, 46); }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

QCheckBox {{ spacing: 8px; background: transparent; }}
QCheckBox::indicator, QTreeWidget#repoChoices::indicator {{ width: 15px; height: 15px; border: 1px solid {C.LINE_STRONG}; border-radius: 3px; background: {C.RAISED}; }}
QCheckBox::indicator:hover {{ border-color: {C.SIGNAL_LINE}; }}
QCheckBox::indicator:checked, QTreeWidget#repoChoices::indicator:checked {{ background: {C.SIGNAL}; border-color: {C.SIGNAL}; image: url("{_asset("check.svg")}"); }}
QCheckBox::indicator:disabled {{ background: {C.PANEL}; border-color: {C.LINE}; }}
QCheckBox:disabled {{ color: {C.FAINT}; }}
QCheckBox#ack[ready="true"] {{ color: {C.SIGNAL}; }}


QMenu {{ background: {C.PANEL}; border: 1px solid {C.LINE_STRONG}; padding: 5px; }}
QMenu::item {{ padding: 6px 28px 6px 10px; border-radius: 3px; }}
QMenu::item:selected {{ background: {C.HOVER}; }}
QMenu::item:disabled {{ color: {C.FAINT}; }}
QMenu::separator {{ height: 1px; background: {C.LINE}; margin: 5px 4px; }}
QMenu::icon {{ padding-left: 8px; }}
QToolTip {{ background: {C.RAISED}; color: {C.TEXT}; border: 1px solid {C.LINE_STRONG}; padding: 5px 7px; }}

QScrollArea {{ border: 0; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QFrame#popup {{ background: {C.PANEL}; border: 1px solid {C.SIGNAL_LINE}; border-radius: 8px; }}
QFrame#popup QLabel {{ background: transparent; }}
QWidget#popupHead {{ background: {C.RAISED}; border-top-left-radius: 7px; border-top-right-radius: 7px; border-bottom: 1px solid {C.LINE}; }}
QWidget#popupFoot {{ background: {C.PANEL}; border-bottom-left-radius: 7px; border-bottom-right-radius: 7px; border-top: 1px solid {C.LINE}; }}
QLabel#popupTitle {{ font-family: {m}; font-size: 10pt; color: {C.TEXT}; }}
QLabel#hoverDoc {{ color: {C.DIM}; }}
QLabel#hoverPlace {{ font-family: {m}; font-size: 8.5pt; color: {C.DIM}; }}
QListWidget#places {{ border: 0; border-radius: 0; border-right: 1px solid {C.LINE}; background: {C.PANEL}; }}
QListWidget#places::item {{ padding: 0; }}
QToolButton#chip, QToolButton#chipWarn {{ font-family: {m}; font-size: 8.5pt; color: {C.DIM}; background: transparent; border: 1px solid {C.LINE_STRONG}; border-radius: 11px; padding: 1px 9px 1px 7px; min-height: 18px; }}
QToolButton#chip:hover, QToolButton#chipWarn:hover {{ color: {C.TEXT}; background: {C.HOVER}; }}
QToolButton#chip:checked {{ color: {C.SIGNAL}; background: {C.SIGNAL_SOFT}; border-color: {C.SIGNAL_LINE}; }}
QToolButton#chipWarn {{ color: {C.AMBER}; }}
QToolButton#chipWarn:checked {{ background: {C.AMBER_SOFT}; border-color: #6a4c18; }}
QFrame#remarkRow {{ background: transparent; border: 0; border-bottom: 1px solid {C.LINE}; }}
QFrame#remarkRow:hover {{ background: {C.RAISED}; }}
QWidget#palette {{ background: {C.PANEL}; border-left: 1px solid {C.LINE}; }}
QToolButton#tool {{ background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 0; }}
QToolButton#tool:hover {{ background: {C.HOVER}; border-color: {C.LINE_STRONG}; }}
QToolButton#tool:pressed {{ background: {C.SIGNAL_SOFT}; }}
QToolButton#tool:disabled {{ background: transparent; border-color: transparent; }}
QPushButton#once {{ color: {C.SIGNAL}; border-color: {C.SIGNAL_LINE}; background: {C.SIGNAL_SOFT}; font-family: {m}; font-weight: 700; padding: 8px 14px; }}
QPushButton#once:hover {{ background: #133746; }}
QPushButton#once:disabled {{ color: {C.FAINT}; background: {C.PANEL}; border-color: {C.LINE}; }}
QPushButton#finish {{ padding: 8px 14px; }}
QPushButton#finish[ready="true"] {{ color: {C.VOID}; background: {C.ADDED}; border-color: #8df0c4; font-weight: 600; }}
QPushButton#finish[ready="true"]:hover {{ background: #63e8b1; }}
QToolButton#statusAction {{ color: {C.TEXT}; background: {C.RAISED}; border: 1px solid {C.LINE_STRONG}; padding: 0 5px 0 7px; min-height: 17px; max-height: 17px; }}
QToolButton#statusAction:hover {{ background: {C.HOVER}; border-color: {C.SIGNAL_LINE}; }}
QFrame#todoCard {{ background: {C.AMBER_SOFT}; border: 1px solid #8a6420; border-radius: 6px; }}
QFrame#todoCard QLabel {{ background: transparent; }}

QFrame#card {{ background: {C.PANEL}; border: 1px solid {C.LINE}; border-radius: 6px; }}
QFrame#card QLabel {{ background: transparent; }}
QFrame#card QWidget#shortcutRow {{ background: transparent; }}
QFrame#card QWidget#shortcutRow QWidget, QFrame#stepCard QWidget {{ background: transparent; }}
QFrame#stepCard {{ background: {C.SIGNAL_SOFT}; border: 1px solid {C.SIGNAL_LINE}; border-radius: 6px; }}
QLabel#stepTitle {{ font-size: 10.5pt; font-weight: 600; }}
QLabel#stepNumber {{ font-family: {m}; font-size: 10.5pt; font-weight: 700; color: {C.SIGNAL}; }}
QFrame#rule {{ background: {C.LINE}; max-height: 1px; min-height: 1px; border: 0; }}
QLabel#cardTitle {{ font-weight: 600; color: {C.TEXT}; }}
QLabel#bigTitle {{ font-size: 14pt; font-weight: 600; }}
QLabel#keycap {{ font-family: {m}; font-size: 8.5pt; color: {C.TEXT}; background: {C.RAISED}; border: 1px solid {C.LINE_STRONG}; border-bottom: 2px solid {C.LINE_STRONG}; border-radius: 4px; padding: 2px 7px; }}
QFrame#card QWidget#shortcutRow QLabel#keycap, QFrame#stepCard QLabel#keycap {{ background: {C.RAISED}; }}
QLabel#link {{ color: {C.SIGNAL}; }}
QDialogButtonBox QPushButton {{ min-width: 80px; }}
"""


STYLE = stylesheet()


class SyntaxStyle(Style):
    """Code colors tuned to stay readable on the red and green diff backgrounds."""

    name = "patch2repo"
    background_color = C.CODE
    styles = {
        Token: C.TEXT,
        Comment: "italic #687a96",
        Comment.Preproc: "#ff9e64",
        Comment.PreprocFile: "#e9c46a",
        Comment.Special: "italic #8fa3c0",
        Keyword: "#c099ff",
        Keyword.Constant: "#ff9e64",
        Keyword.Type: "#5ed4dc",
        Keyword.Namespace: "#c099ff",
        Operator: "#89ddff",
        Operator.Word: "#c099ff",
        Punctuation: "#93a4c0",
        Name: C.TEXT,
        Name.Builtin: "#82aaff",
        Name.Builtin.Pseudo: "#ff8fa8",
        Name.Function: "#82aaff",
        Name.Function.Magic: "#82aaff",
        Name.Class: "#ffc777",
        Name.Namespace: "#ffc777",
        Name.Decorator: "#ffc777",
        Name.Exception: "#ff9e64",
        Name.Constant: "#ff9e64",
        Name.Label: "#89ddff",
        Name.Tag: "#ff8fa8",
        Name.Attribute: "#ffc777",
        Name.Variable.Magic: "#ff8fa8",
        String: "#e9c46a",
        String.Escape: "#ff9e64",
        String.Interpol: "#89ddff",
        String.Doc: "italic #a8b6cc",
        Number: "#ff9e64",
        Generic.Heading: "bold #82aaff",
        Generic.Subheading: "bold #89ddff",
        Generic.Inserted: C.ADDED,
        Generic.Deleted: C.REMOVED,
        Generic.Emph: "italic",
        Generic.Strong: "bold",
        Error: "#ff5f7e",
    }
