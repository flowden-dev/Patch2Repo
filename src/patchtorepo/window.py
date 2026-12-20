from __future__ import annotations

import logging
import os
import re
import traceback
from collections import deque
from pathlib import Path, PurePosixPath

from PySide6.QtCore import QByteArray, QEvent, QSignalBlocker, QSize, Qt, QThread, QTimer, QUrl
from PySide6.QtGui import (
    QAction,
    QColor,
    QDesktopServices,
    QIcon,
    QKeySequence,
    QSyntaxHighlighter,
    QTextCharFormat,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTabWidget,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import __version__, icons
from . import notes as patch_notes
from .components import (
    ROLE_BRANCH,
    ROLE_INDEX,
    ROLE_INFO,
    ROLE_STATUS,
    DropOverlay,
    EmptyState,
    FileDelegate,
    NotesView,
    RepoCombo,
    ReviewMeter,
    ScanStrip,
    SearchField,
    StatusBanner,
    app_pixmap,
    file_tag,
)
from .desktop import open_in_editor, resolve_editor, reveal
from .diff import display_text, render
from .engine import Applied, ApplyError, Engine, Review
from .git import Git
from .integration import install_menu, menu_state, prune_installations, uninstall_menu
from .notes import Notes
from .overview import ChangeCountDelegate, counts_html
from .patch import Patch, PatchError
from .storage import Store, path_key
from .theme import RESOURCES, C, code_family
from .widgets import DiffView

TAB_COMPARE, TAB_SOURCE, TAB_NOTES, TAB_LOG = range(4)
QUEUE_LIMIT = 20

KEYS = {
    "open": "Ctrl+O",
    "open_next": "Ctrl+Shift+O",
    "save_copy": "Ctrl+Shift+S",
    "settings": "Ctrl+,",
    "scan": "F6",
    "check": "F5",
    "next_change": "F8",
    "prev_change": "Shift+F8",
    "next_file": "Alt+Down",
    "prev_file": "Alt+Up",
    "mark": "Ctrl+Space",
    "find": "Ctrl+F",
    "goto_file": "Ctrl+P",
    "whitespace": "Alt+W",
    "editor": "Ctrl+E",
    "reveal": "Ctrl+Shift+E",
    "copy_commit": "Ctrl+Shift+C",
    "apply": "Ctrl+Return",
    "help": "F1",
}


def natural_key(path: str) -> list:
    name = Path(path).name.casefold()
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", name)]


def read_patch(path: Path) -> tuple[Patch, Notes | None, Path]:
    try:
        patch = Patch.read(path)
    except FileNotFoundError as exc:
        raise PatchError(f"The patch file no longer exists: {path}") from exc
    except IsADirectoryError as exc:
        raise PatchError(f"Choose a patch file, not a folder: {path}") from exc
    except PermissionError as exc:
        raise PatchError(f"The patch file is locked or not readable: {path}") from exc
    return patch, patch_notes.load(path, patch.data, patch.name), path


class Job(QThread):
    def __init__(self, work, parent):
        super().__init__(parent)
        self.work = work
        self.value = None
        self.error = None
        self.trace = ""

    def run(self):
        try:
            self.value = self.work()
        except Exception as exc:
            self.error = exc
            self.trace = traceback.format_exc()


class PatchHighlighter(QSyntaxHighlighter):
    COLORS = (
        (("+++", "---"), C.DIM),
        (("+",), C.ADDED),
        (("-",), C.REMOVED),
        (("@@",), C.SIGNAL),
        (("diff --git",), C.AMBER),
        (
            ("index ", "new file", "deleted file", "rename ", "similarity", "old mode", "new mode"),
            C.FAINT,
        ),
    )

    def highlightBlock(self, text):
        for prefixes, color in self.COLORS:
            if text.startswith(prefixes):
                fmt = QTextCharFormat()
                fmt.setForeground(QColor(color))
                self.setFormat(0, len(text.encode("utf-16-le")) // 2, fmt)
                return


class MainWindow(QMainWindow):
    def __init__(self, store: Store, initial: str | None = None):
        super().__init__()
        self.store = store
        self.engine: Engine | None = None
        self.git_version = ""
        self.patch: Patch | None = None
        self.patch_path: Path | None = None
        self.notes: Notes | None = None
        self.review: Review | None = None
        self._job: Job | None = None
        self._render_jobs: set[Job] = set()
        self._active_render: Job | None = None
        self._render_generation = 0
        self._prefetching: int | None = None
        self._pending_start = "first"
        self._current = -1
        self._queue: deque[str] = deque()
        self._seen: set[int] = set()
        self._reviewed: set[int] = set()
        self._visited: dict[int, set[int]] = {}
        self._all_reviewed_noted = False
        self._candidates = ()
        self._render_cache = {}
        self._draft_dirty = False
        self._draft_editable = False
        self._source_loading = False
        self._source_editing = False
        self._applied = False
        self._last_backup: Path | None = None
        self.setWindowTitle("Patch to Repo")
        icon = QIcon(str(RESOURCES / "app.ico"))
        icon.addFile(str(RESOURCES / "app.svg"))
        self.setWindowIcon(icon)
        self.resize(1440, 900)
        self.setMinimumSize(980, 640)
        self.setAcceptDrops(True)
        self._build()
        family = code_family(self.store.get("code_font", None))
        for editor in self.diff.editors():
            editor.set_code_font(self.store.get("font_size", 11), family)
        self._set_whitespace(self.store.get("show_whitespace", False) is True, save=False)
        geometry = self.store.get("geometry")
        if isinstance(geometry, str):
            self.restoreGeometry(QByteArray.fromBase64(geometry.encode()))
        self._refresh_repos()
        self._update_empty_state()
        QTimer.singleShot(0, lambda: self._initialize(initial))

    def _build(self):
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_header())
        layout.addWidget(self._build_strip())
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(2)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.stack = QStackedWidget()
        self.empty = EmptyState()
        self.empty.open_requested.connect(self.open_dialog)
        self.empty.add_requested.connect(self.add_repo)
        self.stack.addWidget(self.empty)
        self.stack.addWidget(self._build_workspace())
        layout.addWidget(self.stack, 1)
        self.dock = self._build_dock()
        layout.addWidget(self.dock)
        self.overlay = DropOverlay(root)
        self._build_actions()
        self._controls()

    def _tool(self, icon_name, tip, slot, tone="dim", text="", object_name="ghost"):
        button = QToolButton()
        button.setIcon(icons.icon(icon_name, tone))
        button.setIconSize(QSize(16, 16))
        if text:
            button.setText(f" {text}")
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        button.setToolTip(tip)
        button.setAccessibleName(tip.split(" · ")[0])
        button.setObjectName(object_name)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        if slot:
            button.clicked.connect(slot)
        return button

    @staticmethod
    def _button(text, slot, icon_name=None, tone="dim"):
        button = QPushButton(text)
        if icon_name:
            button.setIcon(icons.icon(icon_name, tone))
            button.setText(f" {text}")
        button.clicked.connect(slot)
        return button

    def _build_header(self):
        header = QWidget()
        header.setObjectName("header")
        row = QHBoxLayout(header)
        row.setContentsMargins(14, 9, 10, 9)
        row.setSpacing(10)
        logo = QLabel()
        logo.setPixmap(app_pixmap(26, self.devicePixelRatioF()))
        row.addWidget(logo)
        mark = QLabel(f'patch<span style="color:{C.SIGNAL}">→</span>repo')
        mark.setObjectName("wordmark")
        row.addWidget(mark)
        version = QLabel(__version__)
        version.setObjectName("version")
        row.addWidget(version)
        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.VLine)
        divider.setStyleSheet(f"color: {C.LINE_STRONG};")
        row.addSpacing(6)
        row.addWidget(divider)
        row.addSpacing(6)
        self.patch_icon = QLabel()
        self.patch_icon.setPixmap(icons.pixmap("patch", "dim", 18, self.devicePixelRatioF()))
        row.addWidget(self.patch_icon)
        identity = QVBoxLayout()
        identity.setSpacing(0)
        line = QHBoxLayout()
        line.setSpacing(12)
        self.patch_label = QLabel("No patch loaded")
        self.patch_label.setObjectName("patchName")
        self.patch_label.setTextFormat(Qt.TextFormat.PlainText)
        line.addWidget(self.patch_label)
        self.summary = QLabel("")
        self.summary.setObjectName("patchMeta")
        line.addWidget(self.summary)
        line.addStretch()
        identity.addLayout(line)
        self.note_title = QLabel("")
        self.note_title.setObjectName("noteTitle")
        self.note_title.setTextFormat(Qt.TextFormat.PlainText)
        self.note_title.hide()
        identity.addWidget(self.note_title)
        row.addLayout(identity, 1)
        self.next_patch = QPushButton(icons.icon("layers", "amber"), " Next")
        self.next_patch.setObjectName("queue")
        self.next_patch.setToolTip(f"Open the next queued patch · {KEYS['open_next']}")
        self.next_patch.clicked.connect(self._open_next)
        self.next_patch.hide()
        row.addWidget(self.next_patch)
        self.open_button = self._tool(
            "folder-open", f"Open patch · {KEYS['open']}", self.open_dialog, "text", "Open", ""
        )
        row.addWidget(self.open_button)
        self.settings_button = self._tool(
            "sliders", f"Settings · {KEYS['settings']}", self.settings
        )
        row.addWidget(self.settings_button)
        self.menu_button = self._tool("menu", "More", None)
        self.menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        row.addWidget(self.menu_button)
        return header

    def _build_strip(self):
        strip = QWidget()
        strip.setObjectName("strip")
        column = QVBoxLayout(strip)
        column.setContentsMargins(14, 10, 14, 10)
        column.setSpacing(8)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.repos = RepoCombo()
        self.repos.setMinimumContentsLength(30)
        self.repos.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.repos.setPlaceholderText("Select or add a repository")
        self.repos.setAccessibleName("Repository")
        self.repos.currentIndexChanged.connect(self._repo_changed)
        row.addWidget(self.repos, 1)
        self.scan_strip = ScanStrip()
        self.scan_strip.picked.connect(self._pick_repo)
        row.addSpacing(4)
        row.addWidget(self.scan_strip)
        row.addSpacing(4)
        self.detect_button = self._tool(
            "scan", f"Scan saved repositories · {KEYS['scan']}", self.detect, "signal", "Scan", ""
        )
        self.check_button = self._tool(
            "shield-check", f"Check again · {KEYS['check']}", self.check, "dim", "Check", ""
        )
        self.add_button = self._tool(
            "folder-plus", "Add a repository", self.add_repo, "dim", "Add", ""
        )
        self.folder_button = self._tool("folder", "Open the repository folder", self._open_repo)
        for button in (self.detect_button, self.check_button, self.add_button, self.folder_button):
            row.addWidget(button)
        column.addLayout(row)
        self.status = StatusBanner()
        self.status_label = self.status.label
        column.addWidget(self.status)
        return strip

    def _build_workspace(self):
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setHandleWidth(1)
        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setStyleSheet(f"QWidget#sidebar {{ background: {C.PANEL}; }}")
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(12, 10, 12, 8)
        head.setSpacing(6)
        title = QLabel("Files")
        title.setObjectName("section")
        head.addWidget(title)
        self.file_count = QLabel("")
        self.file_count.setObjectName("count")
        head.addWidget(self.file_count)
        head.addStretch()
        self.viewed = QLabel("")
        self.viewed.setObjectName("count")
        head.addWidget(self.viewed)
        side.addLayout(head)
        self.meter = ReviewMeter()
        meter_row = QHBoxLayout()
        meter_row.setContentsMargins(12, 0, 12, 8)
        meter_row.addWidget(self.meter)
        side.addLayout(meter_row)
        filter_row = QHBoxLayout()
        filter_row.setContentsMargins(10, 0, 10, 8)
        self.file_filter = SearchField("filter", f"Filter files  {KEYS['goto_file']}")
        self.file_filter.textChanged.connect(self._filter_files)
        self.file_filter.returnPressed.connect(self._filter_accept)
        filter_row.addWidget(self.file_filter)
        side.addLayout(filter_row)
        self.files = QTreeWidget()
        self.files.setObjectName("files")
        self.files.setColumnCount(2)
        self.files.setHeaderHidden(True)
        self.files.setItemDelegateForColumn(0, FileDelegate(self.files))
        self.files.setItemDelegateForColumn(1, ChangeCountDelegate(self.files))
        self.files.setRootIsDecorated(False)
        self.files.setIndentation(0)
        self.files.setUniformRowHeights(False)
        self.files.setMouseTracking(True)
        self.files.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.files.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.files.header().setStretchLastSection(False)
        self.files.currentItemChanged.connect(self._file_changed)
        self.files.viewport().installEventFilter(self)
        self.files.installEventFilter(self)
        self.file_filter.installEventFilter(self)
        self.files.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.files.customContextMenuRequested.connect(self._file_menu)
        side.addWidget(self.files, 1)
        self.splitter.addWidget(sidebar)

        main = QWidget()
        content = QVBoxLayout(main)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(0)
        bar = QWidget()
        bar_row = QHBoxLayout(bar)
        bar_row.setContentsMargins(14, 8, 10, 6)
        bar_row.setSpacing(8)
        self.kind_badge = QLabel("")
        self.kind_badge.setObjectName("kindBadge")
        self.kind_badge.hide()
        bar_row.addWidget(self.kind_badge)
        self.file_dir = QLabel("")
        self.file_dir.setObjectName("fileDir")
        self.file_dir.setTextFormat(Qt.TextFormat.PlainText)
        bar_row.addWidget(self.file_dir)
        self.file_title = QLabel("Changes will appear here")
        self.file_title.setObjectName("fileTitle")
        self.file_title.setTextFormat(Qt.TextFormat.PlainText)
        bar_row.addWidget(self.file_title)
        bar_row.addStretch()
        self.mark_button = self._tool(
            "check-circle",
            f"Mark this file reviewed · {KEYS['mark']}",
            self._toggle_mark,
            "dim",
            "Reviewed",
            "",
        )
        self.mark_button.setCheckable(True)
        self.editor_button = self._tool(
            "code", f"Open in editor · {KEYS['editor']}", self._open_in_editor
        )
        self.reveal_button = self._tool(
            "folder-search", f"Show in Explorer · {KEYS['reveal']}", self._reveal_file
        )
        self.copy_path_button = self._tool("copy", "Copy the file path", self._copy_path)
        for button in (
            self.mark_button,
            self.editor_button,
            self.reveal_button,
            self.copy_path_button,
        ):
            bar_row.addWidget(button)
        content.addWidget(bar)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        compare = QWidget()
        comparison = QVBoxLayout(compare)
        comparison.setContentsMargins(0, 0, 0, 0)
        comparison.setSpacing(0)
        toolbar_widget = QWidget()
        toolbar_widget.setStyleSheet(f"background: {C.VOID};")
        toolbar = QHBoxLayout(toolbar_widget)
        toolbar.setContentsMargins(10, 6, 10, 6)
        toolbar.setSpacing(6)
        self.prev_change = self._tool(
            "chevron-up",
            f"Previous change · {KEYS['prev_change']}",
            lambda: self._step_change(-1),
            "text",
            "",
            "",
        )
        self.next_change = self._tool(
            "chevron-down",
            f"Next change, continues in the next file · {KEYS['next_change']}",
            lambda: self._step_change(1),
            "text",
            "",
            "",
        )
        toolbar.addWidget(self.prev_change)
        toolbar.addWidget(self.next_change)
        self.diff = DiffView()
        self.diff.layout().removeWidget(self.diff.summary)
        toolbar.addWidget(self.diff.summary)
        self.diff.visited.connect(self._change_visited)
        toolbar.addSpacing(8)
        self.find_text = SearchField("search", "Find in code")
        self.find_text.setMaximumWidth(240)
        self.find_text.returnPressed.connect(self._find)
        toolbar.addWidget(self.find_text)
        toolbar.addStretch()
        self.whitespace_button = self._tool(
            "pilcrow", f"Show spaces and tabs · {KEYS['whitespace']}", None
        )
        self.whitespace_button.setCheckable(True)
        self.whitespace_button.toggled.connect(self._set_whitespace)
        toolbar.addWidget(self.whitespace_button)
        self.encoding = QComboBox()
        self.encoding.addItems(["Auto", "utf-8", "cp1252", "cp949", "latin-1", "utf-16"])
        self.encoding.setToolTip("Display encoding only. Patch and file bytes are preserved.")
        self.encoding.currentTextChanged.connect(self._encoding_changed)
        toolbar.addWidget(self.encoding)
        comparison.addWidget(toolbar_widget)
        comparison.addWidget(self.diff, 1)
        self.tabs.addTab(compare, icons.icon("columns"), "Compare")

        source_page = QWidget()
        source_layout = QVBoxLayout(source_page)
        source_layout.setContentsMargins(10, 8, 10, 0)
        source_layout.setSpacing(6)
        source_toolbar = QHBoxLayout()
        source_toolbar.setSpacing(6)
        self.edit_button = self._button("Edit draft", self._edit_draft, "edit")
        self.use_draft = self._button("Check edited draft", self._use_draft, "play", "signal")
        self.discard_draft = self._button("Discard edits", self._discard_draft, "undo")
        self.save_copy = self._button("Save copy…", self._save_copy, "save")
        for button in (self.edit_button, self.use_draft, self.discard_draft, self.save_copy):
            source_toolbar.addWidget(button)
        source_toolbar.addStretch()
        source_layout.addLayout(source_toolbar)
        self.source_note = QLabel("The original file stays unchanged. Edits need a new check.")
        self.source_note.setObjectName("faint")
        self.source_note.setWordWrap(True)
        source_layout.addWidget(self.source_note)
        self.source = QPlainTextEdit()
        self.source.setObjectName("source")
        self.source.setReadOnly(True)
        self.source.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.source_highlighter = PatchHighlighter(self.source.document())
        self.source.textChanged.connect(self._source_changed)
        source_layout.addWidget(self.source, 1)
        self.tabs.addTab(source_page, icons.icon("file-code"), "Patch")

        self.notes_view = NotesView()
        self.notes_view.copy_commit.connect(self._copy_commit)
        self.tabs.addTab(self.notes_view, icons.icon("notes"), "Notes")

        self.diagnostics = QPlainTextEdit()
        self.diagnostics.setObjectName("log")
        self.diagnostics.setReadOnly(True)
        self.tabs.addTab(self.diagnostics, icons.icon("terminal"), "Log")
        content.addWidget(self.tabs, 1)
        self.splitter.addWidget(main)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([300, 1140])
        return self.splitter

    def _build_dock(self):
        dock = QWidget()
        dock.setObjectName("dock")
        bottom = QHBoxLayout(dock)
        bottom.setContentsMargins(14, 10, 14, 10)
        bottom.setSpacing(8)
        self.copy_commit_button = self._button(
            "Copy commit message", self._copy_commit, "commit", "signal"
        )
        self.copy_commit_button.setToolTip(f"Copy the commit message · {KEYS['copy_commit']}")
        bottom.addWidget(self.copy_commit_button)
        self.backup_button = self._tool(
            "lifebuoy", "Open the recovery copies folder", self._open_backups, "dim", "Recovery", ""
        )
        bottom.addWidget(self.backup_button)
        bottom.addStretch()
        options = QVBoxLayout()
        options.setSpacing(4)
        self.ack = QCheckBox("I have &reviewed the changes")
        self.ack.setObjectName("ack")
        self.ack.stateChanged.connect(self._controls)
        options.addWidget(self.ack)
        self.close_after_apply = QCheckBox("Close after apply")
        self.close_after_apply.setChecked(self.store.get("close_after_apply", False) is True)
        self.close_after_apply.setToolTip(
            "Remembered. Closes only after a verified apply, never on errors or with patches queued."
        )
        self.close_after_apply.toggled.connect(self._set_close_after_apply)
        options.addWidget(self.close_after_apply)
        bottom.addLayout(options)
        bottom.addSpacing(6)
        self.apply_button = QPushButton(icons.icon("bolt", "void"), " Apply patch")
        self.apply_button.setObjectName("primary")
        self.apply_button.setIconSize(QSize(16, 16))
        self.apply_button.setToolTip("Apply to the working files · Ctrl+Enter")
        self.apply_button.clicked.connect(self.apply)
        self.glow = QGraphicsDropShadowEffect(self.apply_button)
        self.glow.setColor(QColor(63, 224, 255, 150))
        self.glow.setBlurRadius(22)
        self.glow.setOffset(0, 0)
        self.apply_button.setGraphicsEffect(self.glow)
        bottom.addWidget(self.apply_button)
        QWidget.setTabOrder(self.close_after_apply, self.ack)
        QWidget.setTabOrder(self.ack, self.apply_button)
        return dock

    def _action(self, menu, label, shortcut, slot, icon_name=None):
        action = QAction(label, self)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
        if icon_name:
            action.setIcon(icons.icon(icon_name))
        action.triggered.connect(slot)
        self.addAction(action)
        if menu is not None:
            menu.addAction(action)
        return action

    def _build_actions(self):
        menu = QMenu(self)
        self._action(menu, "Open patch…", KEYS["open"], self.open_dialog, "folder-open")
        self._action(menu, "Open next queued patch", KEYS["open_next"], self._open_next, "layers")
        self._action(menu, "Save patch copy…", KEYS["save_copy"], self._save_copy, "save")
        menu.addSeparator()
        self._action(menu, "Scan saved repositories", KEYS["scan"], self.detect, "scan")
        self._action(menu, "Check again", KEYS["check"], self.check, "shield-check")
        self._action(menu, "Add repository…", None, self.add_repo, "folder-plus")
        menu.addSeparator()
        self._action(
            menu, "Next change", KEYS["next_change"], lambda: self._step_change(1), "chevron-down"
        )
        self._action(
            menu,
            "Previous change",
            KEYS["prev_change"],
            lambda: self._step_change(-1),
            "chevron-up",
        )
        self._action(
            menu, "Next file", KEYS["next_file"], lambda: self._step_file(1), "chevrons-down"
        )
        self._action(
            menu, "Previous file", KEYS["prev_file"], lambda: self._step_file(-1), "chevrons-up"
        )
        self._action(menu, "Mark file reviewed", KEYS["mark"], self._toggle_mark, "check-circle")
        self._action(menu, "Find in code", KEYS["find"], self._focus_find, "search")
        self._action(menu, "Go to file", KEYS["goto_file"], self._focus_filter, "filter")
        self._action(
            menu,
            "Show spaces and tabs",
            KEYS["whitespace"],
            self.whitespace_button.toggle,
            "pilcrow",
        )
        self._action(menu, "Open in editor", KEYS["editor"], self._open_in_editor, "code")
        self._action(menu, "Show in Explorer", KEYS["reveal"], self._reveal_file, "folder-search")
        menu.addSeparator()
        self._action(menu, "Copy commit message", KEYS["copy_commit"], self._copy_commit, "commit")
        self._action(menu, "Apply reviewed patch", KEYS["apply"], self.apply, "bolt")
        self._action(menu, "Open recovery copies", None, self._open_backups, "lifebuoy")
        menu.addSeparator()
        self._action(menu, "Settings…", KEYS["settings"], self.settings, "sliders")
        self._action(menu, "Keyboard shortcuts", KEYS["help"], self.help, "keyboard")
        self._action(menu, "About Patch to Repo", None, self.about, "info")
        menu.addSeparator()
        self._action(menu, "Exit", None, self.close, "power")
        for i in range(4):
            self._action(
                None, f"Tab {i + 1}", f"Ctrl+{i + 1}", lambda i=i: self.tabs.setCurrentIndex(i)
            )
        self._action(None, "Apply (keypad)", "Ctrl+Enter", self.apply)
        self.menu_button.setMenu(menu)

    def _status(self, text, tone="info"):
        self.status.set(text, tone)

    def idle(self) -> bool:
        return self._job is None and not self._render_jobs

    def _controls(self, *_):
        busy = self._job is not None
        has_patch = self.patch is not None
        ready = bool(
            self.review
            and self._review_target_matches()
            and not self._draft_dirty
            and not self._applied
        )
        self.close_after_apply.setEnabled(not busy)
        navigable = not busy and bool(self.review) and bool(self.patch)
        for button in (self.prev_change, self.next_change):
            button.setEnabled(
                navigable and (bool(self.diff.rendered.changes) or len(self.patch.files) > 1)
            )
        for control in (
            self.open_button,
            self.settings_button,
            self.add_button,
            self.repos,
            self.file_filter,
            self.files,
            self.encoding,
            self.next_patch,
            self.empty.open_button,
            self.empty.add_button,
        ):
            control.setEnabled(not busy)
        self.detect_button.setEnabled(
            not busy and has_patch and self.engine is not None and not self._draft_dirty
        )
        self.check_button.setEnabled(
            not busy
            and has_patch
            and self.engine is not None
            and self.repos.currentIndex() >= 0
            and not self._draft_dirty
        )
        self.ack.setEnabled(not busy and ready)
        self.apply_button.setEnabled(not busy and ready and self.ack.isChecked())
        self.glow.setEnabled(self.apply_button.isEnabled())
        applied = self._applied and self.review is not None
        if self.apply_button.property("applied") != applied:
            self.apply_button.setProperty("applied", applied)
            self.apply_button.setText(" Applied" if applied else " Apply patch")
            self.apply_button.setIcon(icons.icon("check" if applied else "bolt", "void"))
            self.apply_button.style().unpolish(self.apply_button)
            self.apply_button.style().polish(self.apply_button)
        self.edit_button.setEnabled(not busy and self._draft_editable and self.source.isReadOnly())
        self.use_draft.setEnabled(not busy and self._draft_dirty)
        self.discard_draft.setEnabled(not busy and self._draft_dirty)
        self.save_copy.setEnabled(not busy and has_patch)
        self.folder_button.setEnabled(self.repos.currentIndex() >= 0)
        file_ready = has_patch and self._current >= 0
        self.mark_button.setEnabled(bool(self.review) and file_ready)
        for button in (self.editor_button, self.reveal_button, self.copy_path_button):
            button.setEnabled(file_ready and self.repos.currentIndex() >= 0)
        self.copy_commit_button.setEnabled(bool(self.notes and self.notes.commit))
        self.copy_commit_button.setVisible(bool(self.notes and self.notes.commit))
        self.source.setReadOnly(busy or not self._draft_editable or not self._source_editing)
        self.progress.setVisible(busy)
        self.dock.setVisible(has_patch)
        self.next_patch.setVisible(bool(self._queue))
        self.next_patch.setText(f" Next  {len(self._queue)}")
        if self._queue:
            self.next_patch.setToolTip(
                f"Open {Path(self._queue[0]).name} · {KEYS['open_next']}\n"
                + "\n".join(Path(p).name for p in list(self._queue)[1:6])
            )
        self._update_review_progress()

    def _update_review_progress(self):
        total = len(self.patch.files) if self.patch else 0
        done = len(self._reviewed) if self.review else 0
        self.meter.set_progress(done, total if self.review else 0)
        self.viewed.setText(f"{done}/{total} reviewed" if self.review and total else "")
        everything = bool(self.review and total and done == total)
        if self.ack.property("ready") != everything:
            self.ack.setProperty("ready", everything)
            self.ack.style().unpolish(self.ack)
            self.ack.style().polish(self.ack)

    def _run(self, message, work, success, failure=None):
        if self._job:
            return
        self._status(message, "busy")
        job = Job(work, self)
        self._job = job

        def finished():
            self._job = None
            self._controls()
            if job.error is not None:
                self.diagnostics.appendPlainText(str(job.error))
                logging.getLogger(__name__).error(
                    "Background operation: %s\n%s", job.error, job.trace
                )
                if isinstance(job.error, ApplyError) and job.error.backup:
                    self._last_backup = job.error.backup
                    self.diagnostics.appendPlainText(f"Recovery bundle: {job.error.backup}")
                if failure:
                    failure(job.error)
                else:
                    self._status(str(job.error).splitlines()[0], "error")
            else:
                success(job.value)
            job.deleteLater()
            self._controls()

        job.finished.connect(finished)
        self._controls()
        job.start()

    def _initialize(self, initial=None):
        def opened():
            if not initial and self._queue:
                self._open_next()
            if initial:
                first = sorted([initial, *self._queue], key=natural_key)[0]
                if first != initial:
                    self._queue.remove(first)
                    self._queue.append(initial)
                    self._queue = deque(sorted(self._queue, key=natural_key))
                self.open_path(first)

        def success(engine):
            self.engine = engine
            self._status("Ready. Open a patch, drop one here, or right-click one in Explorer.")
            if self.store.recovered:
                self._status(
                    f"The settings file was damaged and has been set aside as {self.store.recovered.name}. "
                    "Saved repositories need to be added again.",
                    "warn",
                )
            self._update_empty_state()
            opened()

        def failed(error):
            self._status(str(error).splitlines()[0], "error")
            self._update_empty_state()
            opened()

        def start():
            git = Git(self.store.get("git", ""))
            version = git.run(None, "--version").stdout.decode("utf-8", "replace").strip()
            return Engine(git, self.store.folder), version

        def unpack(result):
            engine, self.git_version = result
            success(engine)

        self._run("Looking for Git…", start, unpack, failed)

    def _update_empty_state(self):
        repos = len(self._saved_repos())
        git = self.git_version or (
            "Git not found" if self.engine is None and self._job is None else ""
        )
        noun = "repository" if repos == 1 else "repositories"
        self.empty.facts.setText(f"{git}    {repos} saved {noun}".strip())

    def _save(self, action):
        try:
            action()
            return True
        except Exception as exc:
            self.diagnostics.appendPlainText(f"Preferences could not be saved: {exc}")
            self._status(f"Preferences could not be saved: {exc}", "error")
            QMessageBox.warning(self, "Preferences could not be saved", str(exc))
            return False

    def _review_target_matches(self):
        selected = self.repos.currentData()
        return bool(
            self.review
            and selected
            and os.path.normcase(os.path.normpath(selected))
            == os.path.normcase(os.path.normpath(str(self.review.repo.root)))
        )

    def _reset_review_progress(self):
        self._seen.clear()
        self._reviewed.clear()
        self._visited.clear()
        self._all_reviewed_noted = False
        for i in range(self.files.topLevelItemCount()):
            self._paint_state(i)

    def _invalidate_review(self, message):
        self.review = None
        self._render_generation += 1
        self._render_cache.clear()
        self._reset_review_progress()
        self.ack.setChecked(False)
        self.diff.clear(message)
        self._controls()

    def _saved_repos(self) -> list[str]:
        try:
            return self.store.repos()
        except Exception as exc:
            self.diagnostics.appendPlainText(f"Saved repositories could not be read: {exc}")
            self._status(f"Saved repositories could not be read: {exc}", "error")
            return []

    def _refresh_repos(self, selected=None, candidates=()):
        with QSignalBlocker(self.repos):
            self.repos.clear()
            known = {path_key(c.root): c for c in candidates}
            seen, paths = set(), []
            for path in [str(c.root) for c in candidates] + self._saved_repos():
                key = path_key(path)
                if key not in seen:
                    seen.add(key)
                    paths.append(path)
            for path in paths:
                c = known.get(path_key(path))
                self.repos.addItem(path, path)
                index = self.repos.count() - 1
                if c:
                    self.repos.setItemData(index, c.status, ROLE_STATUS)
                    self.repos.setItemData(index, c.branch, ROLE_BRANCH)
                    self.repos.setItemData(
                        index, c.reason or "Check passed", Qt.ItemDataRole.ToolTipRole
                    )
                else:
                    self.repos.setItemData(index, path, Qt.ItemDataRole.ToolTipRole)
            index = -1
            if selected:
                index = next(
                    (
                        i
                        for i in range(self.repos.count())
                        if path_key(self.repos.itemData(i)) == path_key(selected)
                    ),
                    -1,
                )
            self.repos.setCurrentIndex(index)
        self.scan_strip.set_selected(self.repos.currentData() or "")
        if self.review and not self._review_target_matches():
            self._invalidate_review("Repository changed. Run Check again before applying.")
        self._update_empty_state()

    def _flag_repos(self, attention: bool):
        if self.repos.property("attention") != attention:
            self.repos.setProperty("attention", attention)
            self.repos.style().unpolish(self.repos)
            self.repos.style().polish(self.repos)

    def _pick_repo(self, path):
        if self._job:
            return
        index = self.repos.findData(path)
        if index >= 0 and index != self.repos.currentIndex():
            self.repos.setCurrentIndex(index)

    def detect(self):
        if self._job or not self.patch or not self.engine or self._draft_dirty:
            return
        self.review = None
        self.ack.setChecked(False)
        self._flag_repos(False)
        patch, engine, repos = self.patch, self.engine, self._saved_repos()
        if not repos:
            self._status(
                "Add your repository once with Add. Later patches are matched against your saved repositories automatically.",
                "warn",
            )
            self.tabs.setCurrentIndex(TAB_SOURCE)
            self._controls()
            return

        def done(candidates):
            self._candidates = candidates
            matches = [c for c in candidates if c.status == "ready"]
            self.diagnostics.appendPlainText(
                "Repository scan (only the target repository is expected to fit):\n"
                + "\n".join(f"  {c.status:<9} {c.root}" for c in candidates)
            )
            selected = matches[0].root if len(matches) == 1 else None
            # an unsuccessful path match is a hint, never a ready selection
            if not matches and candidates and candidates[0].score > 0:
                selected = candidates[0].root
            self._refresh_repos(selected, candidates)
            self.scan_strip.set_results(
                [
                    (str(c.root), Path(c.root).name or str(c.root), c.status, c.reason)
                    for c in candidates
                ],
                self.repos.currentData() or "",
            )
            if len(matches) == 1:
                self.check()
            elif len(matches) > 1:
                self._flag_repos(True)
                self._status(
                    f"{len(matches)} repositories match. Choose the intended repository to continue.",
                    "warn",
                )
                self.diff.clear("Several repositories fit this patch. Pick one above.")
            else:
                applied = [c for c in candidates if c.status == "applied"]
                if applied:
                    self._status(
                        f"This patch looks already applied in {Path(applied[0].root).name}. No saved repository needs it.",
                        "warn",
                    )
                else:
                    self._status(
                        "No saved repository fits this patch. Pick the right one or add it. The Log tab has details.",
                        "warn",
                    )
                self.tabs.setCurrentIndex(TAB_LOG)

        noun = "repository" if len(repos) == 1 else "repositories"
        self._run(f"Scanning {len(repos)} saved {noun}…", lambda: engine.detect(repos, patch), done)

    def add_repo(self):
        if self._job:
            return
        folder = QFileDialog.getExistingDirectory(self, "Add repository")
        if not folder:
            return
        if not self.engine:
            self._status("Git was not found. Set its location in Settings first.", "warn")
            return

        def done(repo):
            if not self._save(lambda: self.store.remember(repo.root)):
                return
            self._refresh_repos(repo.root, self._candidates)
            if self._draft_dirty:
                self._status(
                    "Repository selected. Check the edited draft, or discard edits and run Check again.",
                    "warn",
                )
            elif self.patch:
                self.check()
            else:
                self._status(f"Saved {repo.root}", "ok")

        self._run("Checking repository…", lambda: self.engine.repo_state(Path(folder)), done)

    def _repo_changed(self, *_):
        self.scan_strip.set_selected(self.repos.currentData() or "")
        self._flag_repos(False)
        if self._job:
            return
        self._invalidate_review("Repository changed. A new check and review are required.")
        if self._draft_dirty:
            self._status(
                "Repository selected. Check the edited draft, or discard edits and run Check again.",
                "warn",
            )
        else:
            self.check()

    def check(self):
        if self._job or not self.engine or not self.patch or self._draft_dirty:
            return
        path = self.repos.currentData()
        if not path:
            self._status("Select the intended repository first.", "warn")
            return
        self.review = None
        self._render_generation += 1
        self._reset_review_progress()
        self._render_cache.clear()
        self._applied = False
        self.ack.setChecked(False)
        patch, engine, root = self.patch, self.engine, Path(path)
        self.diff.clear("Building the preview for the selected repository…")
        self.diagnostics.setPlainText(
            f"Patch: {self.patch_path or patch.name}\nSHA-256: {patch.digest}\n"
            f"Selected repository: {root}\nBuilding patch preview…"
        )

        def done(review):
            self.review = review
            saved = self._save(lambda: self.store.remember(review.repo.root))
            # a legacy history entry may name a subfolder; bind the selector to Git's root
            with QSignalBlocker(self.repos):
                index = self.repos.currentIndex()
                self.repos.setItemData(index, str(review.repo.root))
                self.repos.setItemText(index, str(review.repo.root))
                self.repos.setItemData(index, "ready", ROLE_STATUS)
                self.repos.setItemData(index, review.repo.branch_label, ROLE_BRANCH)
                self.repos.setItemData(
                    index, review.diagnostics or "Check passed", Qt.ItemDataRole.ToolTipRole
                )
            self.repos.update()
            self.scan_strip.set_selected(str(review.repo.root))
            self.diagnostics.appendPlainText(
                f"Repository: {review.repo.root}\nBranch: {review.repo.branch_label}\n"
                f"{review.diagnostics or 'Forward check passed and the reverse check did not apply.'}"
            )
            name = review.repo.root.name or str(review.repo.root)
            count = len(review.patch.files)
            files = "file" if count == 1 else "files"
            self._status(
                f"Fits {name} on {review.repo.branch_label}. Review {count} {files}, then apply. F8 walks through every change."
                + (" Git reported warnings, see Log." if review.diagnostics else ""),
                "warn" if review.diagnostics or not saved else "ok",
            )
            if not saved:
                self._status(
                    "Check passed, but repository history could not be saved. See Log.",
                    "warn",
                )
            self.tabs.setCurrentIndex(TAB_COMPARE)
            first = self._visible_rows()[0] if self._visible_rows() else 0
            item = self.files.topLevelItem(first)
            if self.files.currentItem() == item:
                self._file_changed(item, None)
            else:
                self.files.setCurrentItem(item)

        def failed(error):
            self._show_file_header(None, "Preview could not be built")
            with QSignalBlocker(self.repos):
                index = self.repos.currentIndex()
                self.repos.setItemData(index, "failed", ROLE_STATUS)
                self.repos.setItemData(index, str(error), Qt.ItemDataRole.ToolTipRole)
            self.repos.update()
            self.diff.clear("Preview unavailable. See the Patch and Log tabs.")
            self._status(str(error).splitlines()[0], "error")
            self.tabs.setCurrentIndex(TAB_LOG)

        self._run(
            "Checking and building the before/after preview…",
            lambda: engine.review(root, patch),
            done,
            failed,
        )

    def _can_replace(self):
        if self._job:
            return False
        if self._draft_dirty:
            return (
                QMessageBox.question(
                    self,
                    "Discard patch edits?",
                    "The patch draft has unchecked edits. Discard them?",
                    QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                    QMessageBox.StandardButton.Cancel,
                )
                == QMessageBox.StandardButton.Discard
            )
        return True

    def open_dialog(self):
        if self._job:
            return
        start = str(self.patch_path.parent) if self.patch_path else ""
        path, _ = QFileDialog.getOpenFileName(
            self, "Open patch", start, "Patches (*.patch *.diff *.mpatch);;All files (*)"
        )
        if path:
            self.open_path(path)

    def open_path(self, path):
        if self._job:
            self.enqueue(path)
            return
        if not self._can_replace():
            return
        self._run("Reading patch…", lambda: read_patch(Path(path)), self._opened)

    def _queued(self, path) -> bool:
        key = path_key(path)
        current = self.patch_path and path_key(self.patch_path) == key and not self._applied
        return bool(current) or any(path_key(p) == key for p in self._queue)

    def enqueue(self, path):
        if self._queued(path):
            self._status(f"{Path(path).name} is already open or queued.")
            return
        idle = not self._job and QApplication.activeModalWidget() is None
        if idle and (not self.patch or (self._applied and not self._draft_dirty)):
            self.open_path(path)
        elif len(self._queue) < QUEUE_LIMIT:
            self._queue.append(path)
            self._queue = deque(sorted(self._queue, key=natural_key))
            self._controls()
        else:
            self._status("The patch queue is full. Open the additional patch manually.", "warn")

    def _open_next(self):
        if self._queue and self._can_replace():
            path = self._queue.popleft()
            # retain the active draft until the replacement has actually loaded
            self._run("Reading patch…", lambda: read_patch(Path(path)), self._opened)
            self._controls()

    def _opened(self, result):
        patch, notes, path = result
        self.patch_path = path
        self.notes = notes
        self.notes_view.show_notes(notes)
        self._loaded(patch)

    def _loaded(self, patch):
        self.patch = patch
        self.review = None
        self._render_generation += 1
        self._current = -1
        self._applied = False
        self._draft_dirty = False
        self._render_cache.clear()
        self._reset_review_progress()
        self.ack.setChecked(False)
        self.stack.setCurrentIndex(1)
        self.patch_label.setText(patch.name)
        self.patch_label.setToolTip(f"{self.patch_path or patch.name}\nSHA-256 {patch.digest}")
        self.patch_icon.setPixmap(icons.pixmap("patch", "signal", 18, self.devicePixelRatioF()))
        self.setWindowTitle(f"{patch.name} - Patch to Repo")
        binary_count = sum(f.binary for f in patch.files)
        files = "file" if len(patch.files) == 1 else "files"
        summary = f"{len(patch.files)} {files}"
        if binary_count < len(patch.files):
            summary += " &nbsp;&nbsp; " + counts_html(
                sum(f.removed for f in patch.files), sum(f.added for f in patch.files)
            )
        if binary_count:
            summary += f" &nbsp;&nbsp; {binary_count} binary"
        self.summary.setText(summary)
        title = (self.notes.title or "") if self.notes else ""
        self.note_title.setText(title)
        self.note_title.setVisible(bool(title))
        notes_icon = "alert" if self.notes and self.notes.required else "notes"
        notes_tone = (
            "warn"
            if self.notes and self.notes.required
            else ("signal" if self.notes and (self.notes.title or self.notes.commit) else "dim")
        )
        self.tabs.setTabIcon(TAB_NOTES, icons.icon(notes_icon, notes_tone))
        required = self.notes.required if self.notes else 0
        self.tabs.setTabText(TAB_NOTES, f"Notes  {required}" if required else "Notes")
        self.file_count.setText(str(len(patch.files)))
        with QSignalBlocker(self.file_filter):
            self.file_filter.clear()
        with QSignalBlocker(self.files):
            self.files.clear()
            for i, change in enumerate(patch.files):
                info = "binary" if change.binary else f"−{change.removed:,}  +{change.added:,}"
                path = PurePosixPath(change.path)
                folder = str(path.parent) if str(path.parent) != "." else ""
                item = QTreeWidgetItem([change.path, info])
                item.setData(0, ROLE_INDEX, i)
                tag, color = file_tag(change.path, change.binary)
                item.setData(0, ROLE_INFO, (path.name, folder, change.kind, tag, color, "new"))
                origin = change.old or "∅"
                item.setToolTip(0, f"{change.kind}: {origin} → {change.new or '∅'}")
                if not change.binary:
                    item.setData(1, ROLE_INDEX, (change.removed, change.added))
                    item.setToolTip(
                        1, f"Patch: {change.removed:,} lines removed, {change.added:,} lines added"
                    )
                self.files.addTopLevelItem(item)
        self._load_source()
        self.diagnostics.appendPlainText(
            f"\nPatch: {self.patch_path or patch.name}\nSHA-256: {patch.digest}"
        )
        for warning in self.notes.warnings if self.notes else ():
            self.diagnostics.appendPlainText(warning)
        self.diff.clear("A repository check is required for the real before/after preview.")
        self._show_file_header(None, "Select a repository to build the preview")
        if self.engine:
            self.detect()
        else:
            self._status("Patch loaded. Git was not found. Set its location in Settings.", "warn")
            self.tabs.setCurrentIndex(TAB_SOURCE)
        self._controls()

    def _load_source(self):
        self._source_loading = True
        self._source_editing = False
        try:
            raw = self.patch.data
            self._draft_editable = len(raw) <= 512 * 1024 and b"\r" not in raw
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                text = raw.decode("cp1252", "replace")
                self._draft_editable = False
            preview = text[: 2 * 1024 * 1024].replace("\r\n", "\n")
            visible = display_text(preview)
            escaped = visible != preview
            limited = len(raw) > 2 * 1024 * 1024 or len(visible) > 2 * 1024 * 1024
            self.source.setPlainText(visible[: 2 * 1024 * 1024])
            self._draft_editable = (
                self._draft_editable
                and not escaped
                and self.source.toPlainText().encode("utf-8") == raw
            )
            self.source.setReadOnly(True)
            self.source_note.setText(
                "Preview truncated at 2 MiB. Save a copy to inspect every byte."
                if limited
                else "Control characters are shown as ⟦U+…⟧ labels. Read-only. Save copy keeps every byte."
                if escaped
                else "Draft edits use UTF-8 with LF line endings. Keep hunk counts valid. The original file stays unchanged."
                if self._draft_editable
                else "Read-only: editing needs a UTF-8 patch with LF line endings, up to 512 KiB. Apply still uses the original bytes."
            )
        finally:
            self._source_loading = False

    def _visible_rows(self) -> list[int]:
        return [
            i
            for i in range(self.files.topLevelItemCount())
            if not self.files.topLevelItem(i).isHidden()
        ]

    def _paint_state(self, index: int):
        item = self.files.topLevelItem(index)
        if item is None:
            return
        info = item.data(0, ROLE_INFO)
        if not info:
            return
        state = "reviewed" if index in self._reviewed else "seen" if index in self._seen else "new"
        if info[5] != state:
            item.setData(0, ROLE_INFO, (*info[:5], state))

    def _set_reviewed(self, index: int, reviewed: bool):
        if not self.review or not self.patch:
            return
        if reviewed:
            self._reviewed.add(index)
        else:
            self._reviewed.discard(index)
            self._visited.pop(index, None)
        self._paint_state(index)
        if index == self._current:
            with QSignalBlocker(self.mark_button):
                self.mark_button.setChecked(reviewed)
        self._update_review_progress()
        total = len(self.patch.files)
        if len(self._reviewed) == total and not self._all_reviewed_noted:
            self._all_reviewed_noted = True
            if total > 1 and self.status.tone in ("ok", "info"):
                self._status(
                    f"All {total} files reviewed. Confirm with Alt+R, then apply with Ctrl+Enter.",
                    "ok",
                )

    def _toggle_mark(self):
        if self.review and self._current >= 0:
            self._set_reviewed(self._current, self._current not in self._reviewed)

    def _change_visited(self, change_index: int):
        if not self.review or self._current < 0:
            return
        visited = self._visited.setdefault(self._current, set())
        visited.add(change_index)
        if len(visited) >= len(self.diff.rendered.changes) and self._current not in self._reviewed:
            self._set_reviewed(self._current, True)

    def _show_file_header(self, change, message: str = ""):
        if change is None:
            self.kind_badge.hide()
            self.file_dir.setText(message)
            self.file_title.setText("")
            return
        path = PurePosixPath(change.path)
        self.kind_badge.setText(change.kind.lower())
        self.kind_badge.setProperty("kind", change.kind)
        self.kind_badge.style().unpolish(self.kind_badge)
        self.kind_badge.style().polish(self.kind_badge)
        self.kind_badge.show()
        folder = str(path.parent)
        self.file_dir.setText(f"{folder}/" if folder != "." else "")
        title = path.name
        if change.kind in ("Renamed", "Copied") and change.old:
            title += f"   ← {change.old}"
        self.file_title.setText(title)

    def _file_changed(self, current, previous=None):
        if not current or not self.patch:
            return
        index = current.data(0, ROLE_INDEX)
        change = self.patch.files[index]
        self._current = index
        start, self._pending_start = self._pending_start, "first"
        self._show_file_header(change)
        with QSignalBlocker(self.mark_button):
            self.mark_button.setChecked(index in self._reviewed)
        self._controls()
        if not self.review:
            self.diff.clear(
                "Check a repository to see the real result. The full patch is in the Patch tab."
            )
            return
        encoding = self.encoding.currentText()
        key = (index, encoding)
        line_counts = None if change.binary else (change.removed, change.added)
        if key in self._render_cache:
            self._show_rendered(index, self._render_cache[key], line_counts, start)
            self._prefetch(index)
            return
        self._render_generation += 1
        generation = self._render_generation
        review = self.review
        before, after = review.pair(index)
        self.diff.clear("Preparing comparison…")
        job = Job(lambda: render(before, after, change.path, encoding), self)
        self._render_jobs.add(job)
        self._active_render = job

        def finished():
            self._render_jobs.discard(job)
            if self._active_render is job:
                self._active_render = None
            job.deleteLater()
            if generation != self._render_generation or self.review is not review:
                return
            if job.error is not None:
                logging.getLogger(__name__).error("Render: %s\n%s", job.error, job.trace)
                self.diagnostics.appendPlainText(str(job.error))
                self.review = None
                self.ack.setChecked(False)
                self.diff.clear("Comparison unavailable. See Log and run Check again.")
                self._status(str(job.error).splitlines()[0], "error")
                self._controls()
                return
            self._cache(key, job.value)
            self._show_rendered(index, job.value, line_counts, start)
            self._prefetch(index)

        job.finished.connect(finished)
        job.start()

    def _cache(self, key, rendered):
        # keep a small bounded cache rather than a second full patch in memory
        if key not in self._render_cache and len(self._render_cache) >= 8:
            self._render_cache.pop(next(iter(self._render_cache)))
        self._render_cache[key] = rendered

    def _show_rendered(self, index, rendered, line_counts, start="first"):
        self.diff.show_render(rendered, line_counts, start)
        self._seen.add(index)
        if not rendered.changes:
            self._set_reviewed(index, True)
        self._paint_state(index)
        self._controls()

    def _prefetch(self, index):
        if self._prefetching is not None or not self.review or not self.patch:
            return
        rows = self._visible_rows()
        following = next((i for i in rows if i > index), None)
        encoding = self.encoding.currentText()
        if following is None or (following, encoding) in self._render_cache:
            return
        review = self.review
        change = self.patch.files[following]
        before, after = review.pair(following)
        job = Job(lambda: render(before, after, change.path, encoding), self)
        self._prefetching = following
        self._render_jobs.add(job)

        def finished():
            self._render_jobs.discard(job)
            self._prefetching = None
            job.deleteLater()
            if job.error is None and self.review is review:
                self._cache((following, encoding), job.value)

        job.finished.connect(finished)
        job.start()

    def _select_file(self, index: int, start: str = "first"):
        item = self.files.topLevelItem(index)
        if item is None:
            return
        self._pending_start = start
        if self.files.currentItem() is item:
            self._file_changed(item)
        else:
            self.files.setCurrentItem(item)
        self._pending_start = "first"

    def _step_file(self, direction: int, start: str = "first"):
        rows = self._visible_rows()
        if not rows or not self.patch:
            return False
        if self._current in rows:
            position = rows.index(self._current) + direction
        else:
            position = 0 if direction > 0 else len(rows) - 1
        wrapped = position < 0 or position >= len(rows)
        self._select_file(rows[position % len(rows)], start)
        return wrapped

    def _step_change(self, direction: int):
        if self._job or not self.review or not self.patch:
            return
        if self._active_render is not None:
            return
        rows = self._visible_rows()
        if self.diff.rendered.changes and (not self.diff.at_edge(direction) or len(rows) <= 1):
            self.diff.navigate(direction)
            return
        if len(rows) <= 1:
            return
        wrapped = self._step_file(direction, "first" if direction > 0 else "last")
        if wrapped:
            self._status(
                "Wrapped to the first file." if direction > 0 else "Wrapped to the last file."
            )

    def _encoding_changed(self, *_):
        item = self.files.currentItem()
        if item is not None:
            self._file_changed(item)

    def _filter_files(self, text):
        if not self.patch:
            return
        needle = text.casefold()
        for i, change in enumerate(self.patch.files):
            self.files.topLevelItem(i).setHidden(needle not in change.path.casefold())

    def _filter_accept(self):
        rows = self._visible_rows()
        if rows:
            self._select_file(rows[0])
            self.files.setFocus()

    def _focus_filter(self):
        self.file_filter.setFocus()
        self.file_filter.selectAll()

    def _focus_find(self):
        self.tabs.setCurrentIndex(TAB_COMPARE)
        self.find_text.setFocus()
        self.find_text.selectAll()

    def _find(self):
        found = self.diff.find(self.find_text.text())
        self.find_text.setToolTip("" if found else "No match in either pane")
        self.find_text.setProperty("missing", not found)
        self.find_text.style().unpolish(self.find_text)
        self.find_text.style().polish(self.find_text)

    def _set_whitespace(self, visible: bool, save: bool = True):
        with QSignalBlocker(self.whitespace_button):
            self.whitespace_button.setChecked(visible)
        for editor in self.diff.editors():
            editor.show_whitespace(visible)
        if save:
            self._save(lambda: self.store.set("show_whitespace", visible))

    def _current_file(self) -> tuple[Path, int] | None:
        if not self.patch or self._current < 0:
            return None
        root = self.repos.currentData()
        if not root:
            return None
        change = self.patch.files[self._current]
        after_side = self._applied and change.new is not None
        relative = change.new if after_side else (change.old or change.new)
        editor = self.diff.right if after_side else self.diff.left
        line = editor.current_line_number() or 1
        return Path(root).joinpath(*relative.split("/")), line

    def _open_in_editor(self):
        target = self._current_file()
        if not target:
            return
        path, line = target
        if not path.is_file():
            self._status(
                f"{path.name} does not exist yet. Apply the patch first, or open the Patch tab.",
                "warn",
            )
            return
        try:
            editor = resolve_editor(
                self.store.get("editor", "auto"), self.store.get("editor_command", "")
            )
            if editor is None:
                self._status("No editor was found. Choose one in Settings.", "warn")
                return
            open_in_editor(editor, path, line)
            self._status(f"Opened {path.name} in {editor.label}.")
        except (OSError, ValueError) as exc:
            self._status(f"The editor could not start: {exc}", "error")

    def _reveal_file(self):
        target = self._current_file()
        if target:
            try:
                reveal(target[0])
            except OSError as exc:
                self._status(f"Explorer could not open: {exc}", "error")

    def _copy_path(self):
        if self.patch and self._current >= 0:
            path = self.patch.files[self._current].path
            QApplication.clipboard().setText(path)
            self._status(f"Copied {path}")

    def _file_menu(self, point):
        item = self.files.itemAt(point)
        if item is None:
            return
        index = item.data(0, ROLE_INDEX)
        if index != self._current:
            self.files.setCurrentItem(item)
        menu = QMenu(self)
        reviewed = index in self._reviewed
        mark = menu.addAction(
            icons.icon("ring" if reviewed else "check-circle"),
            "Mark as not reviewed" if reviewed else "Mark as reviewed",
        )
        mark.setEnabled(bool(self.review))
        mark.triggered.connect(lambda: self._set_reviewed(index, not reviewed))
        menu.addSeparator()
        menu.addAction(icons.icon("code"), "Open in editor", self._open_in_editor)
        menu.addAction(icons.icon("folder-search"), "Show in Explorer", self._reveal_file)
        menu.addAction(icons.icon("copy"), "Copy path", self._copy_path)
        menu.exec(self.files.viewport().mapToGlobal(point))

    def _edit_draft(self):
        if self._job or not self._draft_editable:
            return
        self._source_editing = True
        self.source.setReadOnly(False)
        self.source.setFocus()
        self._controls()

    def _source_changed(self):
        if self._source_loading or self.source.isReadOnly():
            return
        self._draft_dirty = True
        self.ack.setChecked(False)
        self._status("Patch draft changed. Check the edited draft before applying.", "warn")
        self._controls()

    def _use_draft(self):
        if self._job or not self._draft_dirty:
            return
        raw = self.source.toPlainText().encode("utf-8")
        name = self.patch.name
        self._run("Validating edited patch…", lambda: Patch.parse(raw, name), self._loaded)

    def _discard_draft(self):
        if self._job or not self.patch:
            return
        self._draft_dirty = False
        self._load_source()
        self._status("Draft edits discarded. The loaded patch is restored.")
        if self.review is None:
            self._status("Draft edits discarded. Run Check again for the selected repository.")
        self._controls()

    def _save_copy(self):
        if self._job or not self.patch:
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Save patch copy", self.patch.name, "Patch (*.patch)"
        )
        if path:
            data = (
                self.source.toPlainText().encode("utf-8") if self._draft_dirty else self.patch.data
            )
            try:
                # stage in the same folder so failed writes do not truncate an existing file
                from .util import atomic_write

                atomic_write(Path(path), data)
                self._status(f"Saved a copy as {Path(path).name}.", "ok")
            except OSError as exc:
                QMessageBox.warning(self, "Copy could not be saved", str(exc))

    def _copy_commit(self) -> bool:
        if self.notes and self.notes.commit:
            QApplication.clipboard().setText(self.notes.commit)
            self._status(f"Commit message copied: {self.notes.subject}", "ok")
            return True
        return False

    def _set_close_after_apply(self, checked):
        if not self._save(lambda: self.store.set("close_after_apply", checked)):
            with QSignalBlocker(self.close_after_apply):
                self.close_after_apply.setChecked(not checked)

    def _close_after_success(self):
        if not self._applied or not self.close_after_apply.isChecked():
            return
        if self._queue:
            self._status(
                "Patch applied and verified. More patches are queued, so the window stays open.",
                "ok",
            )
        elif not self._job and not self._draft_dirty:
            self.close()

    def apply(self):
        if (
            self._job
            or not self.review
            or not self.ack.isChecked()
            or self._draft_dirty
            or self._applied
        ):
            return
        if not self._review_target_matches():
            self._invalidate_review("The selected repository differs from this review.")
            self._status("Repository changed. Run Check again before applying.", "warn")
            return
        review, engine = self.review, self.engine
        self.review = None
        self.ack.setChecked(False)

        def done(result: Applied):
            self.review = review
            self._last_backup = result.backup
            self._applied = True
            self.diagnostics.appendPlainText(
                f"\n{result.diagnostics}\nRecovery bundle: {result.backup}"
            )
            if not result.verified:
                self._status(
                    "Git reported success, but the result differs from the preview. Check the Log and the recovery copy.",
                    "warn",
                )
                return
            count = len(review.patch.files)
            files = "file" if count == 1 else "files"
            message = f"Applied and verified: {count} {files} in {review.repo.root.name}. Nothing was staged or committed."
            if (
                self.notes
                and self.notes.commit
                and self.store.get("copy_commit_on_apply", True) is True
            ):
                QApplication.clipboard().setText(self.notes.commit)
                message += " Commit message copied."
            if self._queue:
                message += f" Next queued: {Path(self._queue[0]).name} ({KEYS['open_next']})."
            self._status(message, "ok")
            if self.close_after_apply.isChecked():
                QTimer.singleShot(0, self._close_after_success)

        self._run(
            "Rechecking, saving recovery copies and applying…", lambda: engine.apply(review), done
        )

    def _open_repo(self):
        path = self.repos.currentData()
        if path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    def _open_backups(self):
        folder = self.store.folder / "backups"
        if folder.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
        else:
            QMessageBox.information(
                self,
                "Recovery copies",
                "A recovery ZIP is saved here before each apply. Nothing has been applied yet.",
            )

    def integration_state(self) -> tuple[str, str]:
        return menu_state()

    def settings(self):
        if self._job:
            return
        from .dialogs import SettingsDialog

        dialog = SettingsDialog(self)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        values = dialog.values()
        dialog.deleteLater()
        if not accepted:
            return

        def save_settings():
            from .desktop import resolve_editor as check_editor

            if values["editor"] == "custom":
                check_editor("custom", values["editor_command"])
            git = Git(values["git"])
            version = git.run(None, "--version").stdout.decode("utf-8", "replace").strip()
            stored = {**values, "git": git.executable}
            self.store.set_many(stored)
            return git, version

        def done(result):
            git, self.git_version = result
            self.engine = Engine(git, self.store.folder)
            family = code_family(values["code_font"])
            for editor in self.diff.editors():
                editor.set_code_font(values["font_size"], family)
            self._invalidate_review("Settings changed. Run Check again before applying.")
            self._show_file_header(None, "Run Check again to rebuild the preview")
            self._status("Settings saved. Run Check again before applying.")
            self._update_empty_state()

        self._run("Validating and saving settings…", save_settings, done)

    def _forget_repos(self, paths) -> bool:
        def forget():
            for path in paths:
                self.store.forget(path)

        if not self._save(forget):
            return False
        current = self.repos.currentData()
        if current and any(path_key(p) == path_key(current) for p in paths):
            self.review = None
            self.ack.setChecked(False)
            current = None
        self._candidates = tuple(
            c for c in self._candidates if not any(path_key(p) == path_key(c.root) for p in paths)
        )
        self._refresh_repos(current, self._candidates)
        self.scan_strip.set_results(
            [
                c
                for c in self.scan_strip.cells
                if not any(path_key(p) == path_key(c[0]) for p in paths)
            ],
            current or "",
        )
        noun = "repository" if len(paths) == 1 else "repositories"
        self._status(
            f"Removed {len(paths)} {noun} from the saved list. Their folders are untouched."
        )
        self._controls()
        return True

    def _integration(self, install, dialog):
        dialog.reject()

        def done(warnings):
            if install:
                message = "Explorer menu installed. Right-click a patch and choose Review and apply patch."
                if warnings:
                    message += " " + " ".join(warnings)
                self._status(message, "warn" if warnings else "ok")
            else:
                self._status(
                    "Explorer menu removed. Saved repositories and recovery copies are kept.", "ok"
                )

        def work():
            if install:
                result = install_menu(self.store.folder)
                prune_installations(self.store.folder, {result.target})
                return result.warnings
            uninstall_menu()
            return ()

        self._run("Updating Explorer integration…", work, done)

    def shortcut_groups(self):
        return [
            (
                "Review",
                [
                    (
                        f"{KEYS['next_change']} / {KEYS['prev_change']}",
                        "Next or previous change, across files",
                    ),
                    (f"{KEYS['next_file']} / {KEYS['prev_file']}", "Next or previous file"),
                    (KEYS["mark"], "Mark the file reviewed"),
                    (KEYS["find"], "Find in code"),
                    (KEYS["goto_file"], "Filter and go to a file"),
                    (KEYS["whitespace"], "Show spaces and tabs"),
                    ("Ctrl+1 / Ctrl+4", "Compare, Patch, Notes, Log"),
                ],
            ),
            (
                "Apply",
                [
                    ("Alt+R", "Confirm the review"),
                    ("Ctrl+Enter", "Apply the reviewed patch"),
                    (KEYS["copy_commit"], "Copy the commit message"),
                ],
            ),
            (
                "Patches and repositories",
                [
                    (KEYS["open"], "Open a patch"),
                    (KEYS["open_next"], "Open the next queued patch"),
                    (KEYS["scan"], "Scan saved repositories"),
                    (KEYS["check"], "Check again"),
                    (KEYS["save_copy"], "Save a copy of the patch"),
                ],
            ),
            (
                "Files",
                [
                    (KEYS["editor"], "Open the file in your editor"),
                    (KEYS["reveal"], "Show the file in Explorer"),
                    (KEYS["settings"], "Settings"),
                    (KEYS["help"], "This list"),
                ],
            ),
        ]

    def help(self):
        from .dialogs import ShortcutsDialog

        dialog = ShortcutsDialog(self, self.shortcut_groups())
        dialog.exec()
        dialog.deleteLater()

    def about(self):
        from .dialogs import AboutDialog

        dialog = AboutDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def eventFilter(self, watched, event):
        if watched is self.files.viewport() and event.type() == QEvent.Type.MouseButtonPress:
            item = self.files.itemAt(event.position().toPoint())
            if item is not None and self.review:
                rect = self.files.visualItemRect(item)
                if FileDelegate.state_hit(rect, event.position().toPoint()):
                    index = item.data(0, ROLE_INDEX)
                    self._set_reviewed(index, index not in self._reviewed)
                    return True
        if watched is self.files and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Space and not event.modifiers():
                self._toggle_mark()
                return True
        if watched is self.file_filter and event.type() == QEvent.Type.KeyPress:
            if event.key() == Qt.Key.Key_Down:
                self._filter_accept()
                return True
            if event.key() == Qt.Key.Key_Escape:
                self.file_filter.clear()
                return True
        return super().eventFilter(watched, event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.overlay.setGeometry(self.centralWidget().rect())

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile():
            event.acceptProposedAction()
            self.overlay.setGeometry(self.centralWidget().rect())
            self.overlay.raise_()
            self.overlay.show()

    def dragLeaveEvent(self, event):
        self.overlay.hide()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self.overlay.hide()
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile():
            self.open_path(urls[0].toLocalFile())
            event.acceptProposedAction()

    def closeEvent(self, event):
        if self._job:
            self._status("Wait for the current operation to finish before closing.", "warn")
            event.ignore()
            return
        if not self._can_replace():
            event.ignore()
            return
        self._render_generation += 1
        for job in list(self._render_jobs):
            job.wait()
        self._save(
            lambda: self.store.set("geometry", bytes(self.saveGeometry().toBase64()).decode())
        )
        event.accept()
