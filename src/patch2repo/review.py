"""One patch under review: repository choice, comparison, apply, commit and push."""

from __future__ import annotations

import dataclasses
import logging
import os
import re
from pathlib import Path, PurePosixPath

from PySide6.QtCore import QEvent, QSignalBlocker, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QKeySequence,
    QShortcut,
    QSyntaxHighlighter,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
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

from . import cleanup, helpers, icons
from .codetools import CodeTools
from .comparison import Comparison
from .components import (
    ROLE_BRANCH,
    ROLE_INDEX,
    ROLE_INFO,
    ROLE_STATUS,
    CommitPanel,
    FileDelegate,
    NotesView,
    RepoCombo,
    ReviewMeter,
    ScanStrip,
    SearchField,
    StatusBanner,
    ToolPalette,
    file_tag,
    primary_text,
)
from .desktop import missing_editor_message, open_in_editor, resolve_editor, reveal
from .diff import display_text, utf16_length
from .edits import edit_blocker, editable
from .engine import (
    AlreadyApplied,
    Applied,
    ApplyError,
    CommitError,
    CommitPlan,
    Committed,
    Outdated,
    Progress,
    Pushed,
    commit_message,
    history_mark,
    read_recovery,
    still_reviewed,
)
from .feedback import Subject, looks_like_error, misfit_message, problem_message
from .formatted import FormattedView, decode_images
from .helpers import Turn
from .jobs import Job
from .markdown import is_markdown, preview
from .overview import ChangeCountDelegate, counts_html
from .patch import Patch, PatchError
from .sources import Source, save_patch
from .storage import path_key
from .theme import C
from .updates import Updated, UpdateState, forecast
from .updates import check as check_updates
from .updates import update as install_update
from .widgets import DiffView, SourceEditor

TAB_COMPARE, TAB_SOURCE, TAB_NOTES, TAB_COMMIT, TAB_LOG = range(5)
COMPACT_WIDTH = 1200
STAGES = ("review", "applied", "committed", "pushed")
WORKING = {
    "check": "Checking",
    "update": "Updating",
    "apply": "Applying",
    "commit": "Committing",
    "push": "Pushing",
}
NEXT_LABELS = ("Next change", "Next file", "Next patch", "Back to start")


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
                self.setFormat(0, utf16_length(text), QColor(color))
                return


def misfit_text(error) -> str:
    """Explain a patch that stopped fitting after something else changed its files."""
    clash = re.search(r"patch failed: (.+):\d+", str(error))
    if clash:
        return (
            f"This patch no longer fits: the lines it changes in {clash[1]} are different now. "
            "It needs a new version. Details are in the Log tab."
        )
    return "The patch could not be checked again: " + str(error).splitlines()[0]


def same_patch(backup: Path, patch: Patch) -> bool:
    """Whether a recovery copy belongs to exactly this patch."""
    try:
        return read_recovery(backup).patch == patch.data
    except PatchError:
        return False


def same_root(a, b) -> bool:
    return bool(a and b) and path_key(a) == path_key(b)


class ReviewTab(QWidget):
    """Everything about one patch. The main window hosts one per open patch."""

    changed = Signal()
    chain_finished = Signal(bool)
    repository_written = Signal(str)

    def __init__(self, host, source: Source):
        super().__init__(host.stack)
        self.host = host
        self.source = source
        self.patch: Patch | None = None
        self.notes = source.notes
        self.review = None
        self._job: Job | None = None
        self._job_kind = ""
        self._job_root = ""
        self._job_vital = False
        self._job_files = False
        self._pending = None
        self._render_jobs: set[Job] = set()
        self._active_render: Job | None = None
        self._rendering: dict[tuple[int, str], Job] = {}
        self._render_generation = 0
        self._pending_start = "first"
        self._current = -1
        self._seen: set[int] = set()
        self._reviewed: set[int] = set()
        self._visited: dict[int, set[int]] = {}
        self._all_reviewed_noted = False
        self._candidates = ()
        self._render_cache = {}
        self._draft_dirty = False
        self._draft_editable = False
        self._source_wanted = False
        self._source_loading = False
        self._source_editing = False
        self._applied = False
        self._stage = "review"
        self._plan: CommitPlan | None = None
        self._commit: Committed | None = None
        self._pushed: Pushed | None = None
        self._push_failed = False
        self._ahead = 0
        self._held = ""
        self._ticket = 0
        self._asking = False
        self._settled = False
        self.needs_new_review = False
        self._looking = False
        self._history: tuple | None = None
        self._chain = False
        self._wrote = ""
        self._needs_target = False
        self._revalidate_wanted = False
        self._last_backup: Path | None = None
        self._editing: tuple[int, object] | None = None
        self._doing = ""
        self._failed = ""
        self._switching = False
        self._through = False
        self._misfit = ""
        self._history_id = 0
        self._pending_line: tuple[int, bool, int, int] | None = None
        self._left_shown = ""
        self._build()
        self.host.apply_view_settings(self)
        self.commit_panel.set_message(self.notes.commit if self.notes else "")
        self.notes_view.show_notes(self.notes)
        self._loaded(source.patch)

    # construction

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        # containers go into the window before their content, because Qt works out the style
        # of everything inside a widget again whenever the widget moves
        self.status = StatusBanner(self)
        self.status_label = self.status.label
        self.status.ticked.connect(self._spin)
        layout.addWidget(self._build_strip())
        self.workspace = self._build_workspace()
        layout.addWidget(self.workspace, 1)
        self.dock = self._build_dock()
        layout.addWidget(self.dock)
        layout.addWidget(self.status)
        self._controls()

    def _tool(self, icon_name, tip, slot, tone="dim", text="", object_name="ghost"):
        button = QToolButton()
        button.setIcon(icons.icon(icon_name, tone))
        button.setIconSize(QSize(16, 16))
        if text:
            button.setText(f" {text}")
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            button.setProperty("labelled", True)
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

    def _build_strip(self):
        keys = self.host.KEYS
        strip = QWidget(self)
        strip.setObjectName("strip")
        column = QVBoxLayout(strip)
        column.setContentsMargins(14, 10, 14, 10)
        column.setSpacing(8)
        identity = QHBoxLayout()
        identity.setSpacing(10)
        self.patch_icon = QLabel()
        self.patch_icon.setPixmap(
            icons.pixmap(
                "archive" if self.source.archive else "patch",
                "signal",
                18,
                self.devicePixelRatioF(),
            )
        )
        identity.addWidget(self.patch_icon)
        self.patch_label = QLabel("")
        self.patch_label.setObjectName("patchName")
        self.patch_label.setTextFormat(Qt.TextFormat.PlainText)
        identity.addWidget(self.patch_label)
        self.summary = QLabel("")
        self.summary.setObjectName("patchMeta")
        identity.addWidget(self.summary)
        self.note_title = QLabel("")
        self.note_title.setObjectName("noteTitle")
        self.note_title.setTextFormat(Qt.TextFormat.PlainText)
        self.note_title.hide()
        identity.addSpacing(6)
        identity.addWidget(self.note_title, 1)
        identity.addStretch()
        self.origin = QLabel("")
        self.origin.setObjectName("faint")
        self.origin.setTextFormat(Qt.TextFormat.PlainText)
        identity.addWidget(self.origin)
        column.addLayout(identity)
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
        self.update_button = QPushButton("")
        self.update_button.setObjectName("updates")
        self.update_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.update_button.clicked.connect(self._update_clicked)
        self.update_button.hide()
        row.addWidget(self.update_button)
        self.detect_button = self._tool(
            "scan", f"Scan saved repositories · {keys['scan']}", self.detect, "signal", "Scan", ""
        )
        self.check_button = self._tool(
            "shield-check", f"Check again · {keys['check']}", self.check, "dim", "Check", ""
        )
        self.add_button = self._tool(
            "folder-plus", "Add a repository", self.add_repo, "dim", "Add", ""
        )
        self.folder_button = self._tool("folder", "Open the repository folder", self._open_repo)
        for button in (self.detect_button, self.check_button, self.add_button, self.folder_button):
            row.addWidget(button)
        column.addLayout(row)
        return strip

    def _build_workspace(self):
        keys = self.host.KEYS
        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.splitter.setHandleWidth(1)
        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        self.splitter.addWidget(sidebar)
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
        self.file_filter = SearchField("filter", f"Filter files  {keys['goto_file']}")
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

        main = QWidget()
        self.splitter.addWidget(main)
        content = QVBoxLayout(main)
        content.setContentsMargins(0, 0, 0, 0)
        content.setSpacing(0)
        bar = QWidget(main)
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
            f"Mark this file reviewed · {keys['mark']}",
            self._toggle_mark,
            "dim",
            "Reviewed",
            "",
        )
        self.mark_button.setCheckable(True)
        self.edit_result_button = self._tool(
            "edit",
            f"Edit the result of this file and save it into the patch · {keys['edit_result']}",
            self.edit_result,
            "signal",
            "Edit",
            "",
        )
        self.editor_button = self._tool(
            "code", f"Open in editor · {keys['editor']}", self._open_in_editor
        )
        self.reveal_button = self._tool(
            "folder-search", f"Show in Explorer · {keys['reveal']}", self._reveal_file
        )
        self.copy_path_button = self._tool("copy", "Copy the file path", self._copy_path)
        for button in (
            self.edit_result_button,
            self.mark_button,
            self.editor_button,
            self.reveal_button,
            self.copy_path_button,
        ):
            bar_row.addWidget(button)
        content.addWidget(bar)

        self.tabs = QTabWidget(main)
        self.tabs.setDocumentMode(True)
        content.addWidget(self.tabs, 1)
        compare = QWidget()
        self.tabs.addTab(compare, icons.icon("columns"), "Compare")
        comparison = QVBoxLayout(compare)
        comparison.setContentsMargins(0, 0, 0, 0)
        comparison.setSpacing(0)
        toolbar_widget = QWidget(compare)
        toolbar_widget.setObjectName("compareBar")
        toolbar = QHBoxLayout(toolbar_widget)
        toolbar.setContentsMargins(10, 6, 10, 6)
        toolbar.setSpacing(6)
        self.prev_change = self._tool(
            "chevron-up",
            f"Previous change · {keys['prev_change']}",
            lambda: self._step_change(-1),
            "text",
            "Previous",
            "step",
        )
        self.next_change = self._tool(
            "chevron-down",
            f"Next change, continues in the next file and patch · {keys['next_change']}",
            lambda: self._step_change(1),
            "signal",
            NEXT_LABELS[0],
            "stepNext",
        )
        # the label changes while the user keeps clicking, so the button must not resize
        self.next_change.ensurePolished()
        widths = []
        for label in NEXT_LABELS:
            self.next_change.setText(f" {label}")
            widths.append(self.next_change.sizeHint().width())
        self.next_change.setText(f" {NEXT_LABELS[0]}")
        self.next_change.setFixedWidth(max(widths))
        toolbar.addWidget(self.prev_change)
        toolbar.addWidget(self.next_change)
        self.compare_stack = QStackedWidget(compare)
        self.diff = DiffView(self.compare_stack)
        self.diff.layout().removeWidget(self.diff.summary)
        toolbar.addWidget(self.diff.summary)
        self.diff.visited.connect(self._change_visited)
        self.diff.moved.connect(self.update_next_label)
        toolbar.addSpacing(8)
        self.find_text = SearchField("search", "Find in code")
        self.find_text.setMaximumWidth(240)
        self.find_text.returnPressed.connect(self._find)
        self.find_text.textChanged.connect(lambda: self._show_missing(False))
        toolbar.addWidget(self.find_text)
        toolbar.addStretch()
        self.raw_button = self._tool(
            "markdown",
            f"Show the raw Markdown text · {keys['raw_text']}",
            None,
            "signal",
            "Raw text",
            "",
        )
        self.raw_button.setCheckable(True)
        self.raw_button.toggled.connect(self.host.set_raw_markdown)
        self.raw_button.hide()
        toolbar.addWidget(self.raw_button)
        self.whitespace_button = self._tool(
            "pilcrow", f"Show spaces and tabs · {keys['whitespace']}", None
        )
        self.whitespace_button.setCheckable(True)
        self.whitespace_button.toggled.connect(self.host.set_whitespace)
        toolbar.addWidget(self.whitespace_button)
        self.encoding = QComboBox()
        self.encoding.addItems(["Auto", "utf-8", "cp1252", "cp949", "latin-1", "utf-16"])
        self.encoding.setToolTip("Display encoding only. Patch and file bytes are preserved.")
        self.encoding.currentTextChanged.connect(self._encoding_changed)
        toolbar.addWidget(self.encoding)
        comparison.addWidget(toolbar_widget)
        self.compare_stack.addWidget(self.diff)
        self.compare_stack.addWidget(self._build_edit_page())
        self.tools = CodeTools(self, self.diff)
        self.tools.remarks_changed.connect(self._remarks_changed)
        code_row = QHBoxLayout()
        code_row.setContentsMargins(0, 0, 0, 0)
        code_row.setSpacing(0)
        code_row.addWidget(self.compare_stack, 1)
        code_row.addWidget(self._build_palette())
        comparison.addLayout(code_row, 1)

        source_page = QWidget()
        self.tabs.addTab(source_page, icons.icon("file-code"), "Patch")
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
        self.source_view = QPlainTextEdit()
        self.source_view.setObjectName("source")
        self.source_view.setReadOnly(True)
        self.source_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.source_highlighter = PatchHighlighter(self.source_view.document())
        self.source_view.textChanged.connect(self._source_changed)
        source_layout.addWidget(self.source_view, 1)

        self.notes_view = NotesView()
        self.notes_view.copy_commit.connect(self._copy_commit)
        self.tabs.addTab(self.notes_view, icons.icon("notes"), "Notes")

        self.commit_panel = CommitPanel()
        self.commit_panel.commit_requested.connect(self.commit)
        self.commit_panel.copy_requested.connect(self._copy_commit)
        self.commit_panel.editor.textChanged.connect(self._message_changed)
        self.tabs.addTab(self.commit_panel, icons.icon("commit"), "Commit")

        self.diagnostics = QPlainTextEdit()
        self.diagnostics.setObjectName("log")
        self.diagnostics.setReadOnly(True)
        self.tabs.addTab(self.diagnostics, icons.icon("terminal"), "Log")
        self.tabs.currentChanged.connect(self._page_changed)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([300, 1140])
        return self.splitter

    def _build_palette(self):
        keys = self.host.KEYS
        self.palette_bar = ToolPalette()
        add = self.palette_bar.add
        self.declaration_button = add(
            "declaration",
            f"Show the declaration of a name · {keys['declaration']} or Ctrl+Click",
            lambda: self.tools.ask("declaration"),
        )
        self.references_button = add(
            "references",
            f"Find references in the repository · {keys['references']}",
            lambda: self.tools.ask("references"),
        )
        self.palette_bar.add_gap()
        self.remark_button = add(
            "comment-plus", f"Comment on this line · {keys['remark']}", self.tools.ask_remark
        )
        self.remarks_button = add(
            "comments", "Your comments", lambda: self.tools.show_remarks(self.remarks_button)
        )
        self.palette_bar.add_gap()
        self.cleanup_button = add(
            "comment-off",
            f"Remove code comments the patch adds · {keys['cleanup']}",
            self.remove_comments,
        )
        self.palette_bar.add_gap()
        self.agent_button = add(
            "agent",
            f"Copy a problem with its code for Claude · {keys['agent']}",
            self.copy_for_agent,
            "signal",
        )
        return self.palette_bar

    def _build_edit_page(self):
        page = QWidget(self.compare_stack)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        bar = QWidget(page)
        bar.setObjectName("editBar")
        row = QHBoxLayout(bar)
        row.setContentsMargins(12, 6, 10, 6)
        row.setSpacing(8)
        self.edit_label = QLabel("")
        self.edit_label.setObjectName("dim")
        self.edit_label.setTextFormat(Qt.TextFormat.PlainText)
        row.addWidget(self.edit_label, 1)
        self.save_edit_button = self._button("Save to patch", self.save_edit, "save", "signal")
        self.save_edit_button.setToolTip("Write this file's new result into the patch · Ctrl+S")
        self.cancel_edit_button = self._button("Cancel", self.cancel_edit, "x")
        self.cancel_edit_button.setToolTip("Leave without saving · Esc")
        row.addWidget(self.save_edit_button)
        row.addWidget(self.cancel_edit_button)
        layout.addWidget(bar)
        self.edit_splitter = QSplitter(Qt.Orientation.Horizontal, page)
        self.result_editor = SourceEditor(self.edit_splitter)
        self.result_editor.setObjectName("resultEditor")
        self.edit_preview = FormattedView(self.edit_splitter)
        self.edit_preview.setAccessibleName("Formatted preview of the edit")
        self.edit_preview.line_clicked.connect(self._preview_clicked)
        self.edit_preview.hide()
        self.edit_splitter.setHandleWidth(1)
        self.edit_splitter.addWidget(self.result_editor)
        self.edit_splitter.addWidget(self.edit_preview)
        self.edit_splitter.setSizes([500, 500])
        layout.addWidget(self.edit_splitter, 1)
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(180)
        self._preview_timer.timeout.connect(self._update_preview)
        self.result_editor.textChanged.connect(self._preview_later)
        self.result_editor.cursorPositionChanged.connect(self._preview_follow)
        escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), page)
        escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        escape.activated.connect(self.cancel_edit)
        return page

    def _build_dock(self):
        keys = self.host.KEYS
        dock = QWidget()
        dock.setObjectName("dock")
        bottom = QHBoxLayout(dock)
        bottom.setContentsMargins(14, 10, 14, 10)
        bottom.setSpacing(8)
        self.copy_commit_button = self._button(
            "Copy commit message", self._copy_commit, "commit", "signal"
        )
        self.copy_commit_button.setToolTip(f"Copy the commit message · {keys['copy_commit']}")
        self.backup_button = self._button("Recovery", self.host.open_backups, "lifebuoy")
        self.backup_button.setToolTip("Open the recovery copies folder")
        self.undo_button = self._button("Undo apply", self.undo_apply, "undo", "warn")
        self.undo_button.setToolTip(f"Put back the files from before the apply · {keys['undo']}")
        self.copy_remarks_button = self._button(
            "Copy comments", self.tools.copy_remarks, "comments", "amber"
        )
        self.copy_remarks_button.setToolTip(
            f"Copy your comments as one message · {keys['copy_remarks']}"
        )
        for button in (
            self.copy_commit_button,
            self.backup_button,
            self.undo_button,
            self.copy_remarks_button,
        ):
            bottom.addWidget(button)
        bottom.addStretch()
        self.ack = QCheckBox("I have reviewed the changes")
        self.ack.setObjectName("ack")
        self.ack.setToolTip("Confirms your review. Apply needs it · Alt+R")
        self.ack.stateChanged.connect(self._ack_changed)
        bottom.addWidget(self.ack)
        bottom.addSpacing(6)
        self.once_button = QPushButton(icons.icon("upload", "signal"), "")
        self.once_button.setObjectName("once")
        self.once_button.setIconSize(QSize(16, 16))
        self.once_button.setToolTip(f"This time, apply, commit and push here · {keys['through']}")
        self.once_button.clicked.connect(self.go_through)
        self.apply_button = QPushButton(icons.icon("bolt", "void"), " Apply patch")
        self.apply_button.setObjectName("primary")
        self.apply_button.setIconSize(QSize(16, 16))
        self.apply_button.clicked.connect(self.primary)
        self.glow = QGraphicsDropShadowEffect(self.apply_button)
        self.glow.setColor(QColor(63, 224, 255, 150))
        self.glow.setBlurRadius(22)
        self.glow.setOffset(0, 0)
        self.apply_button.setGraphicsEffect(self.glow)
        bottom.addWidget(self.apply_button)
        self.options_button = QToolButton()
        self.options_button.setObjectName("options")
        self.options_button.setIcon(icons.icon("chevron-down", "text"))
        self.options_button.setToolTip("Choose what the main button does")
        self.options_button.setAccessibleName("Apply options")
        self.options_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.options_button.setMenu(self.host.options_menu)
        bottom.addWidget(self.options_button)
        bottom.addWidget(self.once_button)
        self.finish_button = QPushButton(icons.icon("x", "text"), " Close")
        self.finish_button.setObjectName("finish")
        self.finish_button.setIconSize(QSize(16, 16))
        self.finish_button.clicked.connect(lambda: self.host.finish(self))
        bottom.addWidget(self.finish_button)
        order = (
            self.ack,
            self.apply_button,
            self.options_button,
            self.once_button,
            self.finish_button,
        )
        for first, second in zip(order, order[1:], strict=False):
            QWidget.setTabOrder(first, second)
        # these lose their text first when the window gets narrow
        self._shrinking = (
            (self.backup_button, "Recovery"),
            (self.copy_commit_button, "Copy commit message"),
            (self.undo_button, "Undo apply"),
            (self.copy_remarks_button, "Copy comments"),
            (self.finish_button, "Close"),
        )
        return dock

    def _fit_dock(self):
        """Keep every button of the bottom bar reachable, with icons only if it has to be."""
        layout = self.dock.layout()
        for button, text in self._shrinking:
            if button.text() != f" {text}":
                button.setText(f" {text}")
        for button, _ in self._shrinking:
            layout.invalidate()
            if layout.sizeHint().width() <= self.width():
                return
            if button.isVisibleTo(self.dock):
                button.setText("")

    # state

    @property
    def engine(self):
        return self.host.engine

    @property
    def store(self):
        return self.host.store

    @property
    def stage(self) -> str:
        return self._stage

    def _status(self, text, tone="info"):
        if self._job is not None and tone != "busy":
            self.status.note(text, tone)
        else:
            self.status.set(text, tone)
        self.changed.emit()

    def _spin(self, frame: int):
        if self._doing:
            self.apply_button.setIcon(
                icons.spinner_icon(frame, "signal", 16, self.devicePixelRatioF())
            )

    def _begin(self, step: str):
        """Name the step that runs now: apply, commit or push."""
        if not self._doing:
            self.apply_button.setMinimumWidth(self.apply_button.width())
        self._doing = step
        self._failed = ""

    def _fail(self):
        self._failed = self._doing

    def steps(self) -> tuple[tuple[str, str], ...]:
        """Apply, Commit and Push with their state, once the patch is being applied."""
        done = STAGES.index(self._stage)
        doing = "" if self._doing in ("check", "update") else self._doing
        if not done and not doing and not self._failed:
            return ()
        found = []
        for i, name in enumerate(("apply", "commit", "push"), 1):
            if name == self._doing:
                state = "active"
            elif i <= done:
                state = "done"
            elif name == self._failed:
                state = "failed"
            else:
                state = "open"
            found.append((name.capitalize(), state))
        upstream = bool(self._plan and self._plan.upstream)
        pushes = self.host.option("push_after_commit") or self._through
        if found[2][1] == "open" and not upstream and not pushes:
            found.pop()
        return tuple(found)

    def busy(self) -> bool:
        return self._job is not None or self._pending is not None or self._asking

    def can_read(self) -> bool:
        """The comparison stays usable while the patch is checked again, committed or pushed."""
        return bool(self.review and self.patch) and self._editing is None

    def changes_files(self) -> bool:
        """The running work writes files of the repository, and not only its history."""
        return self._job is not None and self._job_files

    def idle(self) -> bool:
        return not self.busy() and not self._render_jobs

    def job_scope(self) -> tuple[str, str] | None:
        return (self._job_kind, self._job_root) if self._job is not None else None

    def ready_to_apply(self) -> bool:
        return bool(
            not self.busy()
            and self.review
            and self._review_target_matches()
            and not self._draft_dirty
            and not self._applied
            and self._editing is None
            and self.ack.isChecked()
        )

    def can_commit(self) -> bool:
        return bool(not self.busy() and self._applied and self._stage == "applied" and self.review)

    def commits_elsewhere(self) -> bool:
        return self.host.commits_elsewhere(self.review.repo.root if self.review else self.target())

    def offers_commit(self) -> bool:
        return self.can_commit() and not self.commits_elsewhere()

    def can_push(self) -> bool:
        return bool(
            not self.busy()
            and self._stage == "committed"
            and self._commit is not None
            and (self._push_failed or self._has_unpushed())
        )

    def _has_unpushed(self) -> bool:
        return bool(self._plan and self._plan.upstream and self._ahead)

    def finished(self) -> bool:
        """Nothing left to do here: committed, and pushed when the branch has an upstream."""
        if self._stage == "committed":
            return not self._push_failed and not self._has_unpushed()
        return self._stage == "pushed"

    def can_undo(self) -> bool:
        return bool(
            not self.busy()
            and self._applied
            and self._stage == "applied"
            and self._last_backup
            and self.review
        )

    def can_go_through(self) -> bool:
        """Whether applying, committing and pushing in one go is possible from here."""
        if self._stage == "applied":
            return self.can_commit() and not (self._plan and self._plan.problem)
        if self._stage == "committed":
            return self.can_push()
        return self.ready_to_apply()

    def current_change(self):
        """The file of the patch that is on screen."""
        if not self.patch or not 0 <= self._current < len(self.patch.files):
            return None
        return self.patch.files[self._current]

    def index_of(self, path: str, after: bool = True) -> int:
        """The position of a file in the patch, by its new or its old name."""
        for i, change in enumerate(self.patch.files if self.patch else ()):
            if path == (change.new if after else change.old):
                return i
        return -1

    def subject(self) -> Subject:
        """What messages about this patch call it."""
        repo = self.review.repo if self.review else None
        notes = self.notes
        return Subject(
            self.title(),
            Path(self.target()).name if self.target() else "",
            repo.branch.decode("utf-8", "replace").strip() if repo else "",
            self._commit.short
            if self._commit
            else repo.head.decode("ascii", "replace").strip()[:7]
            if repo
            else "",
            (notes.title or notes.subject) if notes else "",
            self._stage,
        )

    def has_message(self) -> bool:
        return bool(self.commit_panel.message().strip())

    def all_reviewed(self) -> bool:
        return bool(self.review and self.patch and len(self._reviewed) == len(self.patch.files))

    def target(self) -> str:
        return self.repos.currentData() or ""

    def title(self) -> str:
        return self.patch.name if self.patch else self.source.name

    def state(self) -> tuple[str, str, str]:
        """(icon, tone, words) for the tab bar."""
        if self._editing is not None:
            return "edit", "warn", "editing a file"
        if self._draft_dirty:
            return "edit", "warn", "draft edited, check it again"
        if self.busy():
            return "scan", "signal", "working"
        if self._stage == "pushed":
            return "upload", "ok", "committed and pushed"
        if self._stage == "committed":
            return "commit", "ok", "committed"
        if self._applied:
            return "check-circle", "ok", "applied"
        if self.review:
            if self.ack.isChecked():
                return "bolt", "signal", "reviewed, ready to apply"
            if self.all_reviewed():
                return "check-circle", "signal", "all files reviewed"
            return "eye", "signal", f"{len(self._reviewed)}/{len(self.patch.files)} files reviewed"
        tone = self.status.tone
        if tone == "error":
            return "x-circle", "error", "check failed"
        if tone == "warn":
            return "alert", "warn", "needs attention"
        return "ring", "dim", "waiting for a repository"

    def _controls(self, *_):
        busy = self.busy()
        engine = self.engine is not None
        has_patch = self.patch is not None
        editing = self._editing is not None
        locked = busy or self.host.window_busy() or editing
        ready = bool(
            self.review
            and self._review_target_matches()
            and not self._draft_dirty
            and not self._applied
            and not editing
        )
        navigable = self.can_read()
        for button in (self.prev_change, self.next_change):
            button.setEnabled(navigable and (bool(self.diff.changes) or len(self.patch.files) > 1))
        for control in (self.file_filter, self.files, self.encoding):
            control.setEnabled(navigable or not locked)
        for control in (self.add_button, self.repos):
            control.setEnabled(not locked and not self._applied)
        self.detect_button.setEnabled(
            not locked and has_patch and engine and not self._draft_dirty and not self._applied
        )
        self.check_button.setEnabled(
            not locked
            and has_patch
            and engine
            and self.repos.currentIndex() >= 0
            and not self._draft_dirty
            and not self._applied
        )
        self.ack.setEnabled(not locked and ready)
        self._update_primary(locked, ready)
        self.edit_button.setEnabled(
            not locked
            and self._draft_editable
            and self.source_view.isReadOnly()
            and not self._applied
        )
        self.use_draft.setEnabled(not locked and self._draft_dirty)
        self.discard_draft.setEnabled(not locked and self._draft_dirty)
        self.save_copy.setEnabled(not locked and has_patch)
        self.folder_button.setEnabled(self.repos.currentIndex() >= 0)
        file_ready = has_patch and self._current >= 0
        self.mark_button.setEnabled(bool(self.review) and file_ready and not editing)
        self.edit_result_button.setEnabled(
            not locked
            and bool(self.review)
            and file_ready
            and not self._applied
            and not self._draft_dirty
        )
        self.save_edit_button.setEnabled(editing and not busy)
        self.cancel_edit_button.setEnabled(editing and not busy)
        for button in (self.editor_button, self.reveal_button, self.copy_path_button):
            button.setEnabled(file_ready and self.repos.currentIndex() >= 0)
        has_message = self.has_message()
        self.copy_commit_button.setEnabled(has_message)
        self.copy_commit_button.setVisible(has_message)
        self.commit_panel.button.setEnabled(self.can_commit() and not locked)
        self.commit_panel.editor.setReadOnly(self._stage != "review" and self._stage != "applied")
        self.source_view.setReadOnly(
            busy or not self._draft_editable or not self._source_editing or self._applied
        )
        self.declaration_button.setEnabled(bool(self.review) and not editing)
        self.references_button.setEnabled(bool(self.review) and not editing)
        self.remark_button.setEnabled(bool(self.review) and file_ready and not editing)
        self.remarks_button.setEnabled(bool(self.tools.remarks))
        self.cleanup_button.setEnabled(
            not locked and bool(self.review) and not self._applied and not self._draft_dirty
        )
        self.agent_button.setEnabled(not locked and has_patch and bool(self.target()))
        self.undo_button.setVisible(
            self._applied and self._stage == "applied" and bool(self._last_backup)
        )
        self.undo_button.setEnabled(self.can_undo() and not locked)
        self._update_once(locked)
        self._update_finish()
        self._update_review_progress()
        self._update_raw_button()
        self._update_steps()
        self._fit_dock()
        self._show_update_button(locked)
        self.changed.emit()

    def _update_steps(self):
        steps = self.steps()
        self.status.track.set_steps(steps)
        self.status.track.setVisible(bool(steps) and self.width() >= COMPACT_WIDTH)

    def _update_primary(self, locked: bool, ready: bool):
        elsewhere = self.commits_elsewhere()
        commit_next = self.host.option("commit_after_apply") and not elsewhere
        push_next = self.host.option("push_after_commit")
        stage = self._stage
        done = False
        if not self._applied:
            icon = "bolt"
            text = primary_text(commit_next and self.has_message(), push_next)
            enabled = ready and self.ack.isChecked()
            tip = "Apply to the working files · Ctrl+Enter"
        elif stage == "applied" and elsewhere:
            icon, text, done, enabled = "check", "Applied", True, False
            tip = "Commit and push in your Git program. Patch2Repo notices it."
        elif stage == "applied":
            icon, text = "commit", "Commit and push" if push_next else "Commit"
            enabled = bool(self.review) and not (self._plan and self._plan.problem)
            tip = (
                self._plan.problem
                if self._plan and self._plan.problem
                else "Commit the patch's files with the message from the Commit tab · Ctrl+Enter"
            )
        elif stage == "committed" and self.can_push():
            icon, text, enabled = "upload", "Push", True
            count = f"{self._ahead} commits on " if self._ahead > 1 else ""
            place = self._plan.upstream if self._plan and self._plan.upstream else "its upstream"
            tip = f"Push {count}{self._commit.branch} to {place} · Ctrl+Enter"
        else:
            icon, done, enabled = "check", True, False
            text = (
                "Pushed" if stage == "pushed" else "Committed" if stage == "committed" else "Done"
            )
            tip = ""
        if self._doing:
            text, enabled, done = f"{WORKING[self._doing]}…", False, False
            tip = "Please wait until this is done"
            icon = "working"
        enabled = enabled and not locked
        self.apply_button.setEnabled(enabled)
        self.apply_button.setToolTip(tip)
        self.glow.setEnabled(enabled)
        if self.apply_button.text() != f" {text}":
            self.apply_button.setText(f" {text}")
        state = "done" if done else ("applied" if self._applied and not enabled else "")
        if self._doing:
            state = "working"
        if (
            self.apply_button.property("state") != state
            or self.apply_button.property("icon") != icon
        ):
            self.apply_button.setProperty("state", state)
            self.apply_button.setProperty("icon", icon)
            if icon == "working":
                self._spin(0)
            else:
                self.apply_button.setIcon(icons.icon(icon, "void" if not done else "ok"))
            self.apply_button.style().unpolish(self.apply_button)
            self.apply_button.style().polish(self.apply_button)

    def _update_once(self, locked: bool):
        """A second way for repositories that are normally committed in another program."""
        shown = self.commits_elsewhere() and self._stage in ("review", "applied")
        self.once_button.setVisible(shown)
        if shown:
            applied = self._stage == "applied"
            self.once_button.setText(" Commit and push" if applied else " Apply, commit, push")
            self.once_button.setEnabled(self.can_go_through() and not locked)

    def _update_finish(self):
        ready = self.finished() or self._settled
        if self.finish_button.property("ready") != ready:
            self.finish_button.setProperty("ready", ready)
            self.finish_button.setIcon(icons.icon("x", "void" if ready else "text", None))
            self.finish_button.style().unpolish(self.finish_button)
            self.finish_button.style().polish(self.finish_button)
        last = self.host.tab_count() <= 1
        self.finish_button.setToolTip(
            f"Close {'Patch2Repo' if last else 'this patch'} · {self.host.KEYS['finish']}"
        )

    def _remarks_changed(self):
        count = len(self.tools.remarks)
        self.remarks_button.set_count(count)
        self.copy_remarks_button.setVisible(bool(count))
        self._controls()

    def _update_review_progress(self):
        total = len(self.patch.files) if self.patch else 0
        done = len(self._reviewed) if self.review else 0
        self.meter.set_progress(done, total if self.review else 0)
        self.viewed.setText(f"{done}/{total} reviewed" if self.review and total else "")
        everything = bool(self.review and total and done == total and not self._applied)
        if self.ack.property("ready") != everything:
            self.ack.setProperty("ready", everything)
            self.ack.style().unpolish(self.ack)
            self.ack.style().polish(self.ack)

    def _ack_changed(self, *_):
        self._controls()

    def toggle_ack(self):
        if self.ack.isEnabled():
            self.ack.toggle()

    # background jobs

    def _run(
        self, message, work, success, failure=None, kind="read", root=None, vital=False, files=True
    ):
        """Start work off the UI thread. Vital work writes something and is never cancelled.
        Work with `files` off only writes history, so the code can still be read and searched."""
        if self._job or self._pending:
            return False
        vital = vital or kind == "write"
        files = files and kind == "write"
        request = (message, work, success, failure, kind, str(root) if root else "", vital, files)
        if not self.host.may_start(self, kind, request[5]):
            self._pending = request
            self._status(f"Waiting for another patch to finish. Then: {message}", "busy")
            self._controls()
            return True
        self._start(request)
        return True

    def resume(self) -> bool:
        if self._pending is None or self._job is not None:
            return False
        request = self._pending
        if not self.host.may_start(self, request[4], request[5]):
            return False
        self._pending = None
        self._start(request)
        return True

    def _start(self, request):
        message, work, success, failure, kind, root, vital, files = request
        if files:
            self.host.stop_code_tools(root)
        self._status(message, "busy")
        job = Job(work, self)
        self._job = job
        self._job_kind, self._job_root, self._job_vital = kind, root, vital
        self._job_files = files

        def finished():
            if job.abandoned:
                return
            self._job = None
            self._job_kind = self._job_root = ""
            self._job_vital = self._job_files = False
            self._controls()
            if job.error is not None:
                self.diagnostics.appendPlainText(str(job.error))
                logging.getLogger("patch2repo").error(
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
            if not self.busy() and self.status.working:
                self._status("Done.")
            self._controls()
            self._catch_up()
            self.host.job_finished(self)

        job.finished.connect(finished)
        self._controls()
        job.start()

    def _catch_up(self):
        """Run the check that a change in the repository asked for while this tab was busy."""
        if self._revalidate_wanted and not self.busy() and self._editing is None:
            self._revalidate_wanted = False
            self.revalidate()

    def queued_write(self) -> bool:
        return self._pending is not None and self._pending[6]

    def must_finish(self) -> bool:
        """Work is running that changes files or would be left half done."""
        if self._doing in ("commit", "push"):
            return True
        return self._job is not None and self._job_vital

    def abandon(self) -> list[tuple[Job, str, str]]:
        """Give up reads and previews for good, before the tab or the window closes."""
        self._pending = None
        self._asking = False
        self._revalidate_wanted = False
        self._render_generation += 1
        jobs = [(job, "local", "") for job in self._render_jobs]
        if self._job is not None:
            jobs.append((self._job, self._job_kind, self._job_root))
        self._render_jobs.clear()
        self._rendering.clear()
        self._job = None
        for job, _, _ in jobs:
            job.token.cancel()
        return jobs

    # repositories

    def engine_ready(self):
        if self.patch and not self.review and not self._applied and not self.busy():
            self.detect()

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

    def invalidate_for_settings(self):
        if self._applied:
            return
        self._invalidate_review("Settings changed. Run Check again before applying.")
        self._show_file_header(None, "Run Check again to rebuild the preview")
        self._status("Settings saved. Run Check again before applying.")

    def refresh_repos(self, selected=None):
        if self.busy():
            return
        self._refresh_repos(selected or self.repos.currentData(), self._candidates)

    def _refresh_repos(self, selected=None, candidates=()):
        with QSignalBlocker(self.repos):
            self.repos.clear()
            known = {path_key(c.root): c for c in candidates}
            seen, paths = set(), []
            for path in [str(c.root) for c in candidates] + self.host.saved_repos():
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
        if self.review and not self._review_target_matches() and not self._applied:
            self._invalidate_review("Repository changed. Run Check again before applying.")
        self.commit_panel.set_target(self._target_name())

    def _target_name(self) -> str:
        path = self.repos.currentData()
        return (Path(path).name or path) if path else ""

    def _flag_repos(self, attention: bool):
        if self.repos.property("attention") != attention:
            self.repos.setProperty("attention", attention)
            self.repos.style().unpolish(self.repos)
            self.repos.style().polish(self.repos)

    def _pick_repo(self, path):
        if self.busy() or self._applied:
            return
        index = self.repos.findData(path)
        if index >= 0 and index != self.repos.currentIndex():
            self.repos.setCurrentIndex(index)

    def forget_repos(self, paths):
        if self._applied:
            return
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
        self._controls()

    def detect(self):
        if self.busy() or not self.patch or not self.engine or self._draft_dirty or self._applied:
            return
        self.review = None
        self._settled = False
        self._misfit = ""
        self.ack.setChecked(False)
        self._flag_repos(False)
        patch, engine, repos = self.patch, self.engine, self.host.saved_repos()
        if not repos:
            self._needs_target = True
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
            self._needs_target = len(matches) != 1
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
                if len(applied) == 1:
                    self._refresh_repos(applied[0].root, candidates)
                    self.pick_up(Path(applied[0].root))
                    return
                if applied:
                    self._status(
                        f"This patch is already applied in {len(applied)} repositories. Pick one to commit it there.",
                        "warn",
                    )
                else:
                    waiting = self.host.earlier_open_patch(self)
                    self._status(
                        (
                            f"No saved repository fits yet. It probably needs {waiting} first "
                            "and is checked again after each apply."
                        )
                        if waiting
                        else "No saved repository fits this patch. Pick the right one or add it. The Log tab has details.",
                        "warn",
                    )
                    self._offer_agent(candidates[0].reason if candidates else "")
                self.tabs.setCurrentIndex(TAB_LOG)
                self._look_for_updates()

        def failed(error):
            self._needs_target = True
            self._status(str(error).splitlines()[0], "error")

        noun = "repository" if len(repos) == 1 else "repositories"
        self._run(
            f"Scanning {len(repos)} saved {noun}…",
            lambda: engine.detect(repos, patch),
            done,
            failed,
            kind="scan",
        )

    def add_repo(self):
        if self.busy() or self._applied:
            return
        folder = QFileDialog.getExistingDirectory(self, "Add repository")
        if not folder:
            return
        if not self.engine:
            self._status("Git was not found. Set its location in Settings first.", "warn")
            return
        engine = self.engine

        def done(repo):
            if not self.host.save(lambda: self.store.remember(repo.root)):
                return
            self._refresh_repos(repo.root, self._candidates)
            self.host.repos_changed(self)
            if self._draft_dirty:
                self._status(
                    "Repository selected. Check the edited draft, or discard edits and run Check again.",
                    "warn",
                )
            elif self.patch:
                self.check()
            else:
                self._status(f"Saved {repo.root}", "ok")

        self._run(
            "Checking repository…",
            lambda: engine.repo_state(Path(folder)),
            done,
            kind="read",
            root=folder,
        )

    def _repo_changed(self, *_):
        self.scan_strip.set_selected(self.repos.currentData() or "")
        self.commit_panel.set_target(self._target_name())
        self._flag_repos(False)
        if self.busy():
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
        if self.busy() or not self.engine or not self.patch or self._draft_dirty or self._applied:
            return
        path = self.repos.currentData()
        if not path:
            self._status("Select the intended repository first.", "warn")
            return
        self.review = None
        self._settled = False
        self._misfit = ""
        self._render_generation += 1
        self._reset_review_progress()
        self._render_cache.clear()
        self.ack.setChecked(False)
        patch, engine, root = self.patch, self.engine, Path(path)
        self.diff.clear("Building the preview for the selected repository…")
        self.diagnostics.setPlainText(
            f"Patch: {self.source.location}\nSHA-256: {patch.digest}\n"
            f"Selected repository: {root}\nBuilding patch preview…"
        )

        def done(review):
            self._accept_review(review)

        def failed(error):
            if isinstance(error, AlreadyApplied):
                self.pick_up(root)
                return
            self._show_file_header(None, "Preview could not be built")
            with QSignalBlocker(self.repos):
                index = self.repos.currentIndex()
                self.repos.setItemData(index, "failed", ROLE_STATUS)
                self.repos.setItemData(index, str(error), Qt.ItemDataRole.ToolTipRole)
            self.repos.update()
            self.diff.clear("Preview unavailable. See the Patch and Log tabs.")
            self._status(str(error).splitlines()[0], "error")
            self._offer_agent(str(error))
            self.tabs.setCurrentIndex(TAB_LOG)
            self._look_for_updates()

        self._run(
            "Checking and building the before/after preview…",
            lambda: engine.review(root, patch),
            done,
            failed,
            kind="read",
            root=root,
        )

    def pick_up(self, root: Path):
        """Pick up a patch that is in the working files but was not committed yet."""
        engine, patch, name = self.engine, self.patch, root.name
        host = self.host

        def work():
            review, plan, committed = engine.pick_up(root, patch)
            applies = host.recorded_applies(root, patch)
            backup = next((a for a in applies if same_patch(a[1], patch)), (0, None))
            commit, ahead = None, 0
            if committed or plan.empty:
                commit = engine.last_commit(root, plan.branch)
                ahead = engine.unpushed(root, plan.branch)[1] if plan.branch else 0
            return review, plan, commit, ahead, backup

        def done(result):
            review, plan, commit, ahead, backup = result
            if commit and not (plan.upstream and ahead):
                self._settled = True
                self.diff.clear("This patch is already applied and committed.")
                self._status(
                    f"Already applied, committed and pushed in {name}. Nothing left to do."
                    if plan.upstream
                    else f"Already applied and committed in {name}. Nothing left to commit."
                )
                self.tabs.setCurrentIndex(TAB_LOG)
                return
            self._accept_review(review)
            self._history_id, self._last_backup = backup
            self._applied = True
            self._stage = "committed" if commit else "applied"
            self._plan = plan
            self._commit = commit
            self._ahead = ahead
            self._history = self._mark_history()
            self._show_commit_files(plan)
            self.commit_panel.set_target(self._target_name(), plan.branch, plan.upstream)
            self.commit_panel.show_problem(
                plan.problem or "\n".join(plan.warnings), "error" if plan.problem else "warn"
            )
            step = "Commit and push" if self.host.option("push_after_commit") else "Commit"
            finish = (
                "Commit and push it in your Git program."
                if self.commits_elsewhere()
                else f"Click {step} to finish."
            )
            self._status(
                f"Already committed in {name}, but not pushed yet. {self._push_hint()}"
                if commit
                else f"Already applied in {name}, but not committed yet. {finish}"
            )
            self._controls()

        def failed(error):
            self._settled = True
            self.diff.clear("This patch is already applied.")
            self._status(
                f"This patch looks already applied in {name}. {str(error).splitlines()[0]}", "warn"
            )
            self.tabs.setCurrentIndex(TAB_LOG)

        self._run(
            f"Already applied in {name}. Checking what is left to commit…",
            work,
            done,
            failed,
            kind="read",
            root=root,
        )

    def _accept_review(self, review, keep_progress: bool = False):
        self.review = review
        self._needs_target = False
        self._misfit = ""
        if not keep_progress:
            self.host.save_later(lambda: self.store.remember(review.repo.root))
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
        self._look_for_updates()
        self.scan_strip.set_selected(str(review.repo.root))
        self.commit_panel.set_target(self._target_name(), review.repo.branch_label)
        if keep_progress:
            return
        self.diagnostics.appendPlainText(
            f"Repository: {review.repo.root}\nBranch: {review.repo.branch_label}\n"
            f"{review.diagnostics or 'Forward check passed and the reverse check did not apply.'}"
        )
        if review.dirty:
            self.diagnostics.appendPlainText(
                "Files with uncommitted changes before the patch: " + ", ".join(review.dirty)
            )
        name = review.repo.root.name or str(review.repo.root)
        count = len(review.patch.files)
        files = "file" if count == 1 else "files"
        self._status(
            f"Fits {name} on {review.repo.branch_label}. Click Next change (F8) to walk through {count} {files}."
            + (" Git reported warnings, see Log." if review.diagnostics else ""),
            "warn" if review.diagnostics else "info",
        )
        self.tabs.setCurrentIndex(TAB_COMPARE)
        rows = self._visible_rows()
        item = self.files.topLevelItem(rows[0] if rows else 0)
        if self.files.currentItem() == item:
            self._file_changed(item, None)
        else:
            self.files.setCurrentItem(item)

    def _look_for_updates(self):
        if self.target() and self.shows_updates():
            self.host.look_for_updates(self.target())

    def shows_updates(self) -> bool:
        return not self._settled and self._stage in ("review", "applied")

    def updates_changed(self, state: UpdateState):
        """A result from the server arrived for the selected repository."""
        self._controls()
        if self.busy() or self._applied or self._settled or not state.behind:
            return
        news = f"{state.branch} is {state.missing} behind {state.upstream}"
        if self.review:
            if self.status_label.text().startswith("Fits "):
                offer = "Click Update, or decide" if state.status == "behind" else "Decide"
                self._status(f"Fits {state.name}, but {news}. {offer} when you apply.")
        elif state.status == "behind":
            self._status(
                f"This patch does not fit {state.name} yet, but {news}. "
                "Click Update, then it is checked again.",
                "warn",
            )
            self._offer_agent(self._misfit)
        else:
            self._status(
                f"This patch does not fit {state.name} yet, and {news}. "
                "Pull in your Git program, then click Check.",
                "warn",
            )
            self._offer_agent(self._misfit)

    def _show_update_button(self, locked: bool):
        root = self.target()
        state = self.host.update_state(root)
        running = self.host.update_running(root)
        shown = bool(
            root
            and self.host.checks_updates(root)
            and self.shows_updates()
            and (state.status != "untracked" if state else running)
        )
        self.update_button.setVisible(shown)
        if not shown:
            return
        enabled = not locked and not self._draft_dirty
        if running and (state is None or not state.behind):
            status, icon, text, tip = "busy", "refresh", "Checking…", "Asking the server"
            enabled = False
        elif state.status == "behind":
            status, icon, text = "behind", "save", f"Update  {state.behind}"
            tip = f"{state.missing} on {state.upstream} that you don't have. Click to update:\n"
            tip += "\n".join(f"  {c.subject} ({c.author})" for c in state.commits[:8])
        elif state.status == "diverged":
            status, icon, text = "diverged", "branch", "Not in sync"
            tip = f"{state.branch} and {state.upstream} both have new commits. Click for details."
        elif state.status == "failed":
            status, icon, text = "failed", "alert", "Not checked"
            tip = f"{state.problem} Click to try again."
        else:
            status, icon, text = "current", "check", "Up to date"
            tip = f"{state.branch} has everything from {state.upstream}. Click to check again."
        self.update_button.setEnabled(enabled)
        self.update_button.setToolTip(tip)
        self.update_button.setText(f" {text}")
        if self.update_button.property("state") != status:
            self.update_button.setProperty("state", status)
            tone = {"behind": "warn", "diverged": "warn", "current": "ok"}.get(status, "dim")
            self.update_button.setIcon(icons.icon(icon, tone))
            self.update_button.style().unpolish(self.update_button)
            self.update_button.style().polish(self.update_button)

    def _update_clicked(self):
        state = self.host.update_state(self.target())
        if state is None or self.busy():
            return
        if state.status == "behind":
            self.update_repository(state)
        elif state.status == "diverged":
            self.host.explain_update(state)
        else:
            self.host.look_for_updates(self.target(), force=True, prompts=True)

    def update_repository(self, state: UpdateState):
        """The Update button: bring the branch forward, then check the patch again."""
        if self.busy() or self._editing is not None or self._draft_dirty or not self.engine:
            return

        def then():
            self._doing = ""
            self.apply_button.setMinimumWidth(0)
            if self._applied:
                self._status(f"Updated {state.branch} to {state.upstream}.", "ok")
                self.look_outside(force=True)
            elif self.review:
                self.revalidate(cause="the update")
            else:
                self.check()
            return True

        self._install_update(state, then)

    def _install_update(self, state: UpdateState, then):
        engine = self.engine
        self._begin("update")

        def done(result: Updated):
            commits = "1 commit" if result.commits == 1 else f"{result.commits} commits"
            files = "1 file" if result.files == 1 else f"{result.files} files"
            note = f"\nUpdated {result.branch} to {result.upstream}: {commits}, {files}."
            if result.submodules:
                note += "\nSubmodules have new versions and were not updated: " + ", ".join(
                    result.submodules
                )
            self.diagnostics.appendPlainText(note)
            self.host.repository_updated(self, state)
            then()

        def failed(error):
            self._status(str(error).splitlines()[0], "error")
            self._chain_end(False)
            self.host.look_for_updates(state.root, force=True)

        return self._run(
            f"Updating {state.name} to {state.upstream}…",
            lambda: install_update(engine, state),
            done,
            failed,
            kind="write",
            root=state.root,
        )

    def _with_update_check(self, kind: str, proceed):
        """Make sure the repository is up to date, or that the user knows it is not.

        `proceed` gets the reason to hold back a commit or push, or nothing."""
        host, root = self.host, self.review.repo.root
        if not self._doing:
            self._ticket = host.next_ticket()
        decision = host.update_decision(root)
        if not host.checks_updates(root) and not decision:
            return proceed("")
        state = host.recent_update_state(root)
        if state is not None:
            return self._decide_update(kind, state, "", decision, proceed)
        engine, patch = self.engine, self.patch

        def work():
            found = check_updates(engine, root, prompts=True)
            outlook = ""
            if found.status == "behind" and found.paths & set(patch.paths):
                try:
                    outlook = forecast(engine, found, patch)
                except (PatchError, OSError) as exc:
                    logging.getLogger("patch2repo").warning("Update forecast: %s", exc)
            return found, outlook

        def done(result):
            host.store_update_state(result[0])
            self._decide_update(kind, *result, "", proceed)

        def failed(error):
            self._status(str(error).splitlines()[0], "error")
            self._chain_end(False)

        self._begin("check")
        return self._run(
            f"Checking {root.name} for updates…", work, done, failed, kind="check", root=root
        )

    def _decide_update(self, kind: str, state: UpdateState, outlook: str, choice: str, proceed):
        host = self.host
        asked = ("behind",) if kind == "commit" else ("behind", "diverged", "failed")
        held = f"{state.branch} is {state.missing} behind {state.upstream}" if state.behind else ""
        if state.status not in asked:
            return proceed(held)
        if not choice and host.update_waived(kind, state):
            choice = "skip"
        if state.detail:
            self.diagnostics.appendPlainText(f"\nUpdate check: {state.detail}")
        if not choice:
            self._ask_about_update(
                kind,
                [(state, outlook, sorted(state.paths & set(self.patch.paths)))],
                lambda answer: self._decide_update(kind, state, outlook, answer, proceed),
            )
            return True
        if choice == "cancel":
            self._status("Nothing was applied." if kind == "apply" else "Nothing was committed.")
            self._chain_end(False)
            return False
        if choice == "retry":
            return self._with_update_check(kind, proceed)
        if choice == "update" and state.status == "behind":
            return self._install_update(state, lambda: proceed(""))
        host.waive_update(kind, state)
        return proceed(held)

    def _ask_about_update(self, kind: str, items: list, answered):
        """One question at a time: another patch may already be asking."""
        self._asking = True
        if self.host.asking:
            QTimer.singleShot(
                100, lambda: self._asking and self._ask_about_update(kind, items, answered)
            )
            return
        try:
            choice, stop = self.host.ask_update(kind, items)
        finally:
            self._asking = False
        if stop and choice != "cancel":
            self.host.set_checks_updates(items[0][0].root, False)
        answered(choice)
        self._catch_up()
        self.host.job_finished(self)

    def waits_before(self, other) -> bool:
        """Whether this patch was started before the other one and is not through yet."""
        return bool(self._doing) and 0 < self._ticket < other._ticket

    def checks_before_writing(self) -> bool:
        return self._doing == "check"

    def revalidate(self, failure: str = "", cause: str = "the other change", note: str = ""):
        """Check again after the repository changed. Review marks stay when every file is as
        it was reviewed or as another patch from this window left it. `failure` is why an
        apply stopped before it changed anything."""
        if self._applied or self._draft_dirty or not self.patch or not self.engine:
            return
        if self.busy() or self._editing is not None:
            self._revalidate_wanted = True
            return
        if not self.review:
            if self._needs_target:
                self.detect()
            return
        review, engine, root = self.review, self.engine, self.review.repo.root
        known = self.host.known_states(root)

        def done(fresh):
            if still_reviewed(review, fresh, known) and self.review is review:
                acknowledged = self.ack.isChecked() or bool(failure)
                moved = {
                    i for i in range(len(fresh.patch.files)) if review.pair(i) != fresh.pair(i)
                }
                for key in [k for k in self._render_cache if k[0] in moved]:
                    del self._render_cache[key]
                self._accept_review(fresh, keep_progress=True)
                with QSignalBlocker(self.ack):
                    self.ack.setChecked(acknowledged)
                stale = self._active_render is not None or not self.diff.rendered.left
                item = self.files.currentItem()
                if item is not None and (stale or self._current in moved):
                    self._render_generation += 1
                    self._file_changed(item)
                if failure:
                    self._status(
                        f"Nothing was applied: {failure.rstrip('.')}. You can try again.", "warn"
                    )
                    return
                self._status(
                    note or f"Still fits {root.name} after {cause}. Your review marks are kept.",
                    "ok",
                )
                return
            started = bool(self._reviewed)
            self._render_generation += 1
            self._render_cache.clear()
            self._reset_review_progress()
            self.ack.setChecked(False)
            self._accept_review(fresh)
            if started:
                self._status(
                    f"Files in {root.name} changed since your review. "
                    "The preview is up to date, review it again.",
                    "warn",
                )

        def failed(error):
            if isinstance(error, AlreadyApplied):
                self._invalidate_review("This patch is already applied.")
                self.pick_up(root)
                return
            self._invalidate_review("This patch no longer fits. See Log.")
            self._show_file_header(None, "Preview could not be built")
            self._needs_target = True
            self._status(misfit_text(error), "warn")
            self._offer_agent(str(error))

        self._run(
            f"Checking again after a change in {root.name}…",
            lambda: engine.review(root, review.patch),
            done,
            failed,
            kind="read",
            root=root,
        )

    # patch loading

    def _loaded(self, patch, scan: bool = True):
        edited = self.patch is not None
        self.patch = patch
        self.review = None
        self._settled = False
        self._misfit = ""
        self._render_generation += 1
        self._current = -1
        self._applied = False
        self._stage = "review"
        self._draft_dirty = False
        self._render_cache.clear()
        self._reset_review_progress()
        self.ack.setChecked(False)
        self.patch_label.setText(patch.name)
        self.patch_label.setToolTip(f"{self.source.location}\nSHA-256 {patch.digest}")
        origin = self.source.archive.name if self.source.archive else ""
        self.origin.setText(f"from {origin}" if origin else "")
        self.origin.setToolTip(self.source.location)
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
        self._show_commit_files()
        self._load_source()
        self.diagnostics.appendPlainText(
            f"\nPatch: {self.source.location}\nSHA-256: {patch.digest}"
        )
        for warning in self.notes.warnings if self.notes else ():
            self.diagnostics.appendPlainText(warning)
        self.diff.clear("A repository check is required for the real before/after preview.")
        self._show_file_header(None, "Select a repository to build the preview")
        self._refresh_repos(self.repos.currentData(), self._candidates)
        self.tools.patch_loaded(patch, edited)
        if not scan:
            pass
        elif self.engine:
            self.detect()
        elif self.host.git_missing():
            self._status("Patch loaded. Git was not found. Set its location in Settings.", "warn")
            self.tabs.setCurrentIndex(TAB_SOURCE)
        else:
            self._status("Looking for Git…", "busy")
        self._controls()

    def _show_commit_files(self, plan: CommitPlan | None = None):
        if not self.patch:
            return
        rows = [(change.kind, change.path) for change in self.patch.files]
        marks = {}
        if plan:
            for path in plan.dirty:
                marks[path] = "had local edits"
            for path in plan.edited:
                marks[path] = "changed after apply"
            for path in plan.ignored:
                marks[path] = "ignored, not committed"
        self.commit_panel.show_files(rows, marks)

    def _page_changed(self, index: int):
        if index == TAB_SOURCE and self._source_wanted:
            self._fill_source()
            self._controls()

    def _load_source(self):
        """The text of the patch is only shown once somebody looks at it."""
        self._source_wanted = True
        self._source_editing = self._draft_editable = False
        if self.tabs.currentIndex() == TAB_SOURCE:
            self._fill_source()

    def _fill_source(self):
        self._source_wanted = False
        self._source_loading = True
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
            self.source_view.setPlainText(visible[: 2 * 1024 * 1024])
            self._draft_editable = (
                self._draft_editable
                and not escaped
                and self.source_view.toPlainText().encode("utf-8") == raw
            )
            self.source_view.setReadOnly(True)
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

    # review navigation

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
        if self.host.option("confirm_when_reviewed"):
            if not reviewed:
                self.ack.setChecked(False)
            self.confirm_if_reviewed()
        if len(self._reviewed) == total and not self._all_reviewed_noted:
            self._all_reviewed_noted = True
            if total > 1 and self.status.tone in ("ok", "info"):
                step = self.apply_button.text().strip()
                self._status(
                    f"All {total} files reviewed. Click {step}."
                    if self.ack.isChecked()
                    else f"All {total} files reviewed. Tick the box at the bottom right, then click {step}.",
                    "info",
                )
        self.update_next_label()
        self.changed.emit()

    def confirm_if_reviewed(self):
        """Tick the confirmation for the user once every change was on screen, if they opted in."""
        if (
            self.host.option("confirm_when_reviewed")
            and self.all_reviewed()
            and self._review_target_matches()
            and not self._applied
            and not self._draft_dirty
            and self._editing is None
        ):
            self.ack.setChecked(True)

    def _toggle_mark(self):
        if self.review and self._current >= 0:
            self._set_reviewed(self._current, self._current not in self._reviewed)

    def _change_visited(self, change_index: int):
        if not self.review or self._current < 0 or self._switching:
            return
        visited = self._visited.setdefault(self._current, set())
        visited.add(change_index)
        if len(visited) >= len(self.diff.changes) and self._current not in self._reviewed:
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
        self._render_generation += 1
        if key in self._render_cache:
            self._active_render = None
            self._show_rendered(index, self._render_cache[key], start)
            self._prefetch(index)
            return
        generation, review = self._render_generation, self.review
        self.diff.clear("Preparing comparison…", keep_picture=True)

        def shown(job):
            if generation != self._render_generation or self.review is not review:
                return
            self._active_render = None
            if job.error is not None:
                logging.getLogger("patch2repo").error("Render: %s\n%s", job.error, job.trace)
                self.diagnostics.appendPlainText(str(job.error))
                if not self._applied:
                    self.review = None
                    self.ack.setChecked(False)
                self.diff.clear("Comparison unavailable. See Log and run Check again.")
                self._status(str(job.error).splitlines()[0], "error")
                self._controls()
                return
            self._show_rendered(index, job.value, start)
            self._prefetch(index)

        self._active_render = self._render(key, shown)

    def _render(self, key, shown=None) -> Job:
        """Compare one file in the background. `shown` gets the job when somebody waits for it."""
        running = self._rendering.get(key)
        if running is not None and running.review is self.review:
            running.waiting = shown
            running.turn.urgent = True
            return running
        index, encoding = key
        work, turn = Comparison.of(self.review, index, encoding), Turn(shown is not None)

        def compared():
            rendered = helpers.compare(work, turn)
            if rendered.formatted is None:
                return rendered
            return dataclasses.replace(rendered, formatted=decode_images(rendered.formatted))

        job = Job(compared, self)
        job.review, job.turn, job.waiting = self.review, turn, shown
        self._rendering[key] = job
        self._render_jobs.add(job)

        def finished():
            if job.abandoned:
                return
            self._render_jobs.discard(job)
            if self._rendering.get(key) is job:
                del self._rendering[key]
            job.deleteLater()
            if job.error is None and self.review is job.review:
                self._cache(key, job.value)
            if job.waiting is not None:
                job.waiting(job)

        job.finished.connect(finished)
        job.start()
        return job

    def _image_loader(self):
        """Images of the patch first, then files of the selected repository."""
        return Comparison.of(self.review, self._current, "Auto").picture

    def _update_raw_button(self):
        markdown = bool(self.patch and self._current >= 0) and is_markdown(
            self.patch.files[self._current].path
        )
        editing = self._editing is not None
        available = markdown and (editing or self.diff.rendered.formatted is not None)
        self.raw_button.setVisible(markdown)
        self.raw_button.setEnabled(available)
        self.whitespace_button.setEnabled(not (available and not self.host.raw_markdown) or editing)

    def show_raw_markdown(self, raw: bool):
        with QSignalBlocker(self.raw_button):
            self.raw_button.setChecked(raw)
        if raw != self.diff.raw_text:
            visited = self._visited.pop(self._current, set())
            self._switching = True
            try:
                self._visited[self._current] = self.diff.set_raw_text(raw, visited)
            finally:
                self._switching = False
            if self.diff.change_index >= 0:
                self._change_visited(self.diff.change_index)
        self._show_edit_preview()
        self._update_raw_button()
        self.tools.refresh()
        self.update_next_label()

    def show_line(self, path: str, line: int, after=True, column: int = -1, length: int = 0):
        """Show a line of any file of the patch in the comparison."""
        index = self.index_of(path, after)
        if index < 0 or not self.review or self._editing is not None:
            return
        self.tabs.setCurrentIndex(TAB_COMPARE)
        self._pending_line = (line, after, column, length)
        if index == self._current and self._active_render is None:
            self._go_to_pending_line()
            return
        self.files.topLevelItem(index).setHidden(False)
        self._select_file(index)

    def _go_to_pending_line(self):
        wanted, self._pending_line = self._pending_line, None
        if wanted is None:
            return
        if self.diff.shows_formatted:
            self.host.set_raw_markdown(True)
        line, after, column, length = wanted
        self.diff.show_line(line, after, column, length)

    def _cache(self, key, rendered):
        # keep a small bounded cache rather than a second full patch in memory
        if key not in self._render_cache and len(self._render_cache) >= 8:
            self._render_cache.pop(next(iter(self._render_cache)))
        self._render_cache[key] = rendered

    def _show_rendered(self, index, rendered, start="first"):
        change = self.patch.files[index]
        counts = None if change.binary else (change.removed, change.added)
        self.diff.show_render(rendered, counts, start)
        self._seen.add(index)
        if not self.diff.changes:
            self._set_reviewed(index, True)
        self._update_raw_button()
        self.tools.refresh()
        self._go_to_pending_line()
        self._paint_state(index)
        self._controls()

    def _prefetch(self, index):
        """Have the next file ready before somebody asks for it."""
        if not self.review or not self.patch or self._rendering:
            return
        following = next((i for i in self._visible_rows() if i > index), None)
        key = (following, self.encoding.currentText())
        if following is not None and key not in self._render_cache:
            self._render(key)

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
        if wrapped and direction > 0 and self.host.continue_review(self):
            return False
        self._select_file(rows[position % len(rows)], start)
        return wrapped

    def _step_change(self, direction: int):
        if not self.can_read() or self._active_render is not None:
            return
        rows = self._visible_rows()
        if self.diff.changes and (not self.diff.at_edge(direction) or len(rows) <= 1):
            if self.diff.at_edge(direction) and direction > 0 and self.host.continue_review(self):
                return
            self.diff.navigate(direction)
            return
        if len(rows) <= 1:
            if direction > 0:
                self.host.continue_review(self)
            return
        wrapped = self._step_file(direction, "first" if direction > 0 else "last")
        if wrapped:
            self._status(
                "Wrapped to the first file." if direction > 0 else "Wrapped to the last file."
            )

    def _next_label(self) -> str:
        """Where the Next button leads from here. Mirrors _step_change."""
        if self.diff.changes and not self.diff.at_edge(1):
            return "Next change"
        rows = self._visible_rows()
        if self._current in rows and self._current != rows[-1]:
            return "Next file"
        return "Next patch" if self.host.next_patch(self) else "Back to start"

    def update_next_label(self):
        label = self._next_label() if self.review and self.patch else NEXT_LABELS[0]
        if self.next_change.text().strip() != label:
            self.next_change.setText(f" {label}")

    def start_review(self):
        """Continue here after the previous patch: first unreviewed file, first change."""
        rows = [i for i in self._visible_rows() if i not in self._reviewed] or self._visible_rows()
        if rows:
            self._select_file(rows[0])
        self.diff.setFocus()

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

    def set_page(self, index: int):
        self.tabs.setCurrentIndex(index)

    def focus_filter(self):
        self.file_filter.setFocus()
        self.file_filter.selectAll()

    def focus_find(self):
        self.tabs.setCurrentIndex(TAB_COMPARE)
        self.find_text.setFocus()
        self.find_text.selectAll()

    def _find(self):
        text = self.find_text.text()
        self._show_missing(bool(text) and not self.diff.find(text))

    def _show_missing(self, missing: bool):
        self.find_text.setToolTip("No match in either pane" if missing else "")
        self.find_text.setProperty("missing", missing)
        self.find_text.style().unpolish(self.find_text)
        self.find_text.style().polish(self.find_text)

    def show_whitespace(self, visible: bool):
        with QSignalBlocker(self.whitespace_button):
            self.whitespace_button.setChecked(visible)
        for editor in self.diff.editors():
            editor.show_whitespace(visible)

    def set_code_font(self, size: int, family: str):
        views = (self.diff.formatted, self.edit_preview, self.result_editor)
        for editor in (*self.diff.editors(), *views):
            editor.set_code_font(size, family)

    # files

    def _current_file(self) -> tuple[Path, int] | None:
        if not self.patch or self._current < 0:
            return None
        root = self.repos.currentData()
        if not root:
            return None
        change = self.patch.files[self._current]
        after_side = self._applied and change.new is not None
        relative = change.new if after_side else (change.old or change.new)
        line = self.diff.line_number(after_side)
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
        self.open_file(path, line)

    def open_file(self, path: Path, line: int):
        """Open a file at a line. Visual Studio may take a moment, so this never waits for it."""
        preset = self.store.get("editor", "auto")
        command = self.store.get("editor_command", "")
        programs = self.store.get("editor_paths", {})
        root = Path(self.target()) if self.target() else None

        def work():
            editor = resolve_editor(preset, command, programs)
            return editor, open_in_editor(editor, path, line, root) if editor else False

        def done(result):
            editor, at_line = result
            if editor is None:
                self._status(missing_editor_message(preset), "warn")
                return
            place = f" at line {line}" if at_line and line > 1 else ""
            self._status(f"Opened {path.name}{place} in {editor.label}.")

        self.tools.run(
            "editor",
            work,
            done,
            lambda problem: self._status(f"The editor could not start: {problem}", "error"),
        )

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

    def _open_repo(self):
        path = self.repos.currentData()
        if path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(path))

    # drafts

    def _edit_draft(self):
        if self._source_wanted:
            self._fill_source()
        if self.busy() or not self._draft_editable or self._applied:
            return
        self._source_editing = True
        self.source_view.setReadOnly(False)
        self.source_view.setFocus()
        self._controls()

    def _source_changed(self):
        if self._source_loading or self.source_view.isReadOnly():
            return
        self._draft_dirty = True
        self.ack.setChecked(False)
        self._status("Patch draft changed. Check the edited draft before applying.", "warn")
        self._controls()

    def _use_draft(self):
        if self.busy() or not self._draft_dirty:
            return
        raw = self.source_view.toPlainText().encode("utf-8")
        name = self.patch.name
        self._run(
            "Validating edited patch…", lambda: Patch.parse(raw, name), self._loaded, kind="local"
        )

    def _discard_draft(self):
        if self.busy() or not self.patch:
            return
        self._draft_dirty = False
        self._load_source()
        self._status("Draft edits discarded. The loaded patch is restored.")
        if self.review is None:
            self._status("Draft edits discarded. Run Check again for the selected repository.")
        self._controls()

    def can_close(self) -> bool:
        if self.must_finish():
            return False
        if self._editing is not None and self.result_editor.document().isModified():
            return (
                QMessageBox.question(
                    self,
                    "Discard your edit?",
                    f"Your edit in {self.title()} is not saved into the patch yet. Discard it?",
                    QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                    QMessageBox.StandardButton.Cancel,
                )
                == QMessageBox.StandardButton.Discard
            )
        if self._draft_dirty:
            return (
                QMessageBox.question(
                    self,
                    "Discard patch edits?",
                    f"The draft of {self.title()} has unchecked edits. Discard them?",
                    QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                    QMessageBox.StandardButton.Cancel,
                )
                == QMessageBox.StandardButton.Discard
            )
        return True

    def _save_copy(self):
        if self.busy() or not self.patch:
            return
        start = str((self.source.folder or Path.home()) / self.patch.name)
        path, _ = QFileDialog.getSaveFileName(self, "Save patch copy", start, "Patch (*.patch)")
        if path:
            data = (
                self.source_view.toPlainText().encode("utf-8")
                if self._draft_dirty
                else self.patch.data
            )
            try:
                # stage in the same folder so failed writes do not truncate an existing file
                from .util import atomic_write

                atomic_write(Path(path), data)
                self._status(f"Saved a copy as {Path(path).name}.", "ok")
            except OSError as exc:
                QMessageBox.warning(self, "Copy could not be saved", str(exc))

    # editing the result

    def edit_result(self):
        if (
            self.busy()
            or not self.review
            or self._applied
            or self._draft_dirty
            or self._current < 0
        ):
            return
        if self._editing is not None:
            self.result_editor.setFocus()
            return
        index = self._current
        change = self.patch.files[index]
        reason = edit_blocker(change)
        if not reason:
            try:
                text = editable(self.review.pair(index)[1].content)
            except PatchError as exc:
                reason = str(exc)
        if reason:
            self._status(
                f"{PurePosixPath(change.path).name} cannot be edited here. {reason}", "warn"
            )
            return
        line = self.diff.line_number(True)
        self.result_editor.load(text.text, change.path)
        if self.result_editor.toPlainText() != text.text:
            self._status(
                "This file cannot be shown exactly in the editor, so it cannot be edited here.",
                "warn",
            )
            return
        self.result_editor.setReadOnly(False)
        self._editing = (index, text)
        self.edit_label.setText(
            f"Editing the result of {change.path}. Ctrl+S saves it into the patch, Esc cancels."
        )
        self.tabs.setCurrentIndex(TAB_COMPARE)
        self.result_editor.setLineWrapMode(
            QPlainTextEdit.LineWrapMode.WidgetWidth
            if is_markdown(change.path)
            else QPlainTextEdit.LineWrapMode.NoWrap
        )
        self._show_edit_preview()
        self._update_raw_button()
        self.compare_stack.setCurrentIndex(1)
        self.result_editor.goto(max(0, line - 1))
        self.result_editor.setFocus()
        self._status(
            f"Editing {PurePosixPath(change.path).name}. Your change goes into the patch when you save."
        )
        self._controls()

    def _show_edit_preview(self):
        """Markdown is edited as text with the formatted result beside it."""
        editing = self._editing is not None
        path = self.patch.files[self._editing[0]].path if editing else ""
        shown = editing and is_markdown(path) and not self.host.raw_markdown
        self.edit_preview.setVisible(shown)
        if shown:
            self._update_preview()

    def _preview_later(self):
        if self._editing is not None and self.edit_preview.isVisibleTo(self):
            self._preview_timer.start()

    def _update_preview(self):
        if self._editing is None or not self.review:
            return
        path = self.patch.files[self._editing[0]].path
        content = preview(self.result_editor.toPlainText(), path, self._image_loader())
        if content is None:
            self.edit_preview.hide()
            return
        self.edit_preview.show_content(decode_images(content), keep_position=True)
        self._preview_follow()

    def _preview_follow(self):
        if self._editing is not None and self.edit_preview.isVisibleTo(self):
            self.edit_preview.show_line(self.result_editor.textCursor().blockNumber() + 1)

    def _preview_clicked(self, line: int):
        self.result_editor.goto(line - 1)
        self.result_editor.setFocus()

    def cancel_edit(self, ask: bool = True):
        if self._editing is None or self.busy():
            return
        if (
            ask
            and self.result_editor.document().isModified()
            and QMessageBox.question(
                self,
                "Discard your edit?",
                "Leave the editor without saving your change into the patch?",
                QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            != QMessageBox.StandardButton.Discard
        ):
            return
        self._editing = None
        self.compare_stack.setCurrentIndex(0)
        self._status("Edit discarded. The patch is unchanged.")
        self._controls()
        self._catch_up()

    def save_edit(self):
        if self._editing is None or self.busy():
            return
        index, text = self._editing
        change = self.patch.files[index]
        try:
            data = text.encode(self.result_editor.toPlainText())
        except PatchError as exc:
            self._status(str(exc), "error")
            return
        review = self.review
        if data == review.pair(index)[1].content:
            self._editing = None
            self.compare_stack.setCurrentIndex(0)
            self._status("Nothing changed, so the patch stays as it was.")
            self._controls()
            self._catch_up()
            return
        name = PurePosixPath(change.path).name
        self._store_contents(
            {index: data},
            "Rebuilding the patch with your edit and checking it…",
            lambda target: f"Saved your edit of {name} into {target}.",
            {change.path},
        )

    def _store_contents(self, contents: dict[int, bytes], busy: str, words, reviewed=(), undo=None):
        """Rebuild the patch so that it produces new contents, check it and save it.

        `undo` offers a way back in the status bar with this label."""
        engine, review, old = self.engine, self.review, self.patch
        root = review.repo.root
        wanted = {old.files[i].path: data for i, data in contents.items()}
        earlier = {s.path: s.content for s in review.after if s.path in wanted}

        def build():
            rebuilt = engine.rebuild_files(review, contents)
            fresh = engine.review(root, rebuilt)
            expected = {s.path: s.content for s in review.after} | wanted
            result = {s.path: s.content for s in fresh.after}
            before = {s.path: s.content for s in review.before}
            for name, content in expected.items():
                # a file that is back to its old content is no longer part of the patch
                if result.get(name, before.get(name)) != content:
                    raise PatchError(
                        "The rebuilt patch would not produce exactly your edit. Nothing was saved."
                    )
            return rebuilt, fresh

        def after():
            if undo:
                self.status.offer("undo", undo, lambda: self._restore_patch(old, earlier))

        self._swap_patch(build, wanted, busy, words, set(reviewed), after)

    def _restore_patch(self, patch: Patch, contents: dict[str, bytes]):
        """Take back the last change to the patch."""
        if self.busy() or not self.review or self._applied or self._editing is not None:
            return
        engine, root = self.engine, self.review.repo.root
        self._swap_patch(
            lambda: (patch, engine.review(root, patch)),
            contents,
            "Restoring the patch…",
            lambda _: "The patch is as it was before.",
            set(),
        )

    def _swap_patch(
        self, build, contents: dict[str, bytes], busy, words, reviewed: set, after=None
    ):
        source, root = self.source, self.review.repo.root
        keep = self.store.folder / "patch-edits"
        shown = self.current_change().path if self.current_change() else ""
        reviewed |= {self.patch.files[i].path for i in self._reviewed}

        def work():
            rebuilt, fresh = build()
            target = None
            if source.file is not None or source.archive is not None:
                target = save_patch(source, rebuilt.data, contents, keep)
            return rebuilt, fresh, target

        def done(result):
            rebuilt, fresh, target = result
            self.source = dataclasses.replace(source, patch=rebuilt)
            self._editing = None
            self.compare_stack.setCurrentIndex(0)
            self._loaded(rebuilt, scan=False)
            self._accept_review(fresh)
            self.tools.follow_edit(fresh)
            for i, item in enumerate(rebuilt.files):
                if item.path in reviewed:
                    self._set_reviewed(i, True)
            row = next((i for i, item in enumerate(rebuilt.files) if item.path == shown), 0)
            self._select_file(row)
            where = target.name if target else "this window only. Save copy keeps it"
            self.diagnostics.appendPlainText(f"Saved a change of the patch into {target or where}")
            self._status(
                words(where)
                + ("" if self.ack.isChecked() else " Confirm the review again before applying."),
                "ok",
            )
            if after:
                after()

        self._run(
            busy,
            work,
            done,
            lambda error: self._status(str(error).splitlines()[0], "error"),
            kind="read",
            root=root,
            vital=True,
        )

    # comments the patch adds to the code

    def remove_comments(self):
        if self.busy() or not self.review or self._applied or self._draft_dirty:
            return
        if self._editing is not None:
            return
        review = self.review

        def found(items):
            if not items:
                self._status("This patch adds no comments that can be removed.")
                return
            self._status("Choose the comments to remove.")
            # the dialog must not hold up jobs of other tabs that wait for this one
            QTimer.singleShot(0, lambda: self._choose_comments(review, items))

        self._run(
            "Looking for new comments…",
            lambda: cleanup.find(review),
            found,
            kind="read",
            root=review.repo.root,
        )

    def _choose_comments(self, review, items):
        if self.busy() or self.review is not review:
            return
        from .dialogs import CleanupDialog

        dialog = CleanupDialog(self, items, self._current)
        accepted = dialog.exec() == CleanupDialog.DialogCode.Accepted
        chosen = dialog.chosen()
        dialog.deleteLater()
        if accepted and chosen and self.review is review and not self.busy():
            self._strip_comments(items, chosen)
        else:
            self._status("No comment was removed.")

    def _strip_comments(self, items, chosen):
        review = self.review

        def cleaned(result):
            contents, kept = result
            if not contents:
                self._status("These comments could not be removed without changing code.", "warn")
                return
            count = sum(len(comments) for comments in chosen.values()) - kept
            noun = "comment" if count == 1 else "comments"
            left = f" {kept} had to stay, because removing them would change code." if kept else ""
            self._store_contents(
                contents,
                "Rebuilding the patch without the comments…",
                lambda target: f"Removed {count} {noun} from {target}.{left}",
                undo="Put them back",
            )

        self._run(
            "Removing the comments and comparing the code…",
            lambda: cleanup.cleaned(review, chosen, items),
            cleaned,
            kind="read",
            root=review.repo.root,
        )

    # messages for the author of the patch

    def _offer_agent(self, problem: str):
        """A patch that does not fit needs a new version, so offer the message for it."""
        self._misfit = problem or "The patch does not fit."
        if self.target():
            self.status.offer(
                "agent",
                "Copy for Claude",
                self.copy_for_agent,
                "Copy the error and the code it concerns as one message · "
                + self.host.KEYS["agent"],
            )

    def copy_for_agent(self):
        """One message with a problem and the code it concerns, ready to paste."""
        if self.busy() or not self.patch or not self.engine or self._editing is not None:
            return
        if not self.target():
            self._status("Pick the repository this patch is for first.", "warn")
            return
        root, engine, patch, subject = Path(self.target()), self.engine, self.patch, self.subject()
        if not self.review and not self._applied:
            if not self._misfit:
                self._status("Click Check first.", "warn")
                return
            problem = self._misfit
            self._collect(
                lambda: (misfit_message(engine, root, patch, subject, problem), -1), problem
            )
            return
        from .dialogs import ProblemDialog

        copied = QApplication.clipboard().text()
        dialog = ProblemDialog(self, self.title(), copied if looks_like_error(copied) else "")
        accepted = dialog.exec() == ProblemDialog.DialogCode.Accepted
        text = dialog.text()
        dialog.deleteLater()
        if accepted and text:
            self._collect(lambda: problem_message(engine, root, patch, subject, text))

    def _collect(self, work, misfit: str = ""):
        def done(result):
            message, places = result
            QApplication.clipboard().setText(message)
            code = f" with the code at {places} places" if places > 1 else ""
            code = " with the code at 1 place" if places == 1 else code
            self._status(f"Copied a message{code}. Paste it into your chat.", "ok")
            if misfit:
                self._misfit = misfit

        self._run(
            "Collecting the error and the code for the message…",
            work,
            done,
            kind="read",
            root=self.target(),
        )

    # apply, commit, push

    def _message_changed(self):
        self._controls()

    def _copy_commit(self) -> bool:
        text = self.commit_panel.message().strip()
        if text:
            QApplication.clipboard().setText(text)
            self._status(f"Commit message copied: {text.splitlines()[0]}", "ok")
            return True
        return False

    def primary(self):
        """Ctrl+Enter: the next step for this patch."""
        if self.busy():
            return
        if not self._applied:
            self.apply()
        elif self.offers_commit():
            self.commit()
        elif self.can_push():
            self.push()

    def go_through(self):
        """Apply, commit and push this one patch here, whatever the settings say."""
        if self.busy() or self._editing is not None or not self.can_go_through():
            return False
        if self._stage != "committed" and not self.has_message():
            self.tabs.setCurrentIndex(TAB_COMMIT)
            self.commit_panel.editor.setFocus()
            self._status("Write a commit message first, then click again.", "warn")
            return False
        self._through = True
        if self._stage == "review":
            started = self.apply(chain=True)
        elif self._stage == "applied":
            started = self.commit()
        else:
            started = self.push()
        if not started and not self.busy():
            self._through = False
            self._controls()
        return bool(started)

    def undo_apply(self):
        """Put back the files from before the apply, if nothing changed since."""
        if not self.can_undo():
            return
        engine, backup, review = self.engine, self._last_backup, self.review
        root = review.repo.root

        def done(saved):
            self._applied, self._stage = False, "review"
            self._plan = self._commit = self._last_backup = None
            self._held, self._history, self._left_shown = "", None, ""
            self.host.forget_states(root, saved.paths)
            self.host.update_history(self._history_id, undone=1)
            self._history_id = 0
            self.commit_panel.show_problem("")
            self.commit_panel.show_result("")
            self._show_commit_files()
            self.diagnostics.appendPlainText(f"\nUndone from {backup}")
            self.repository_written.emit(str(root))
            count = len(saved.paths)
            files = "1 file is" if count == 1 else f"{count} files are"
            self.revalidate(note=f"Undone. {files} back to what they were before the patch.")

        def failed(error):
            self._status(str(error).splitlines()[0], "warn")

        self._run(
            f"Undoing the apply in {root.name}…",
            lambda: engine.undo(backup),
            done,
            failed,
            kind="write",
            root=root,
        )

    def show_left_to_do(self):
        """Open the to-do list by itself, once everything else is done."""
        if self._left_shown == self._stage or not self.notes:
            return
        self._left_shown = self._stage
        self.notes_view.show_left_to_do(self.notes)
        self.tabs.setCurrentIndex(TAB_NOTES)

    def apply(self, chain: bool | None = None):
        if self._editing is not None:
            return False
        if self.busy() or not self.review or not self.ack.isChecked() or self._draft_dirty:
            return False
        if self._applied:
            return False
        if not self._review_target_matches():
            self._invalidate_review("The selected repository differs from this review.")
            self._status("Repository changed. Run Check again before applying.", "warn")
            return False
        self.needs_new_review = False
        return self._with_update_check("apply", lambda held: self._apply_reviewed(chain, held))

    def _apply_reviewed(self, chain: bool | None, held: str):
        if self.busy() or not self.review or not self.ack.isChecked():
            self._chain_end(False)
            return False
        review, engine, host = self.review, self.engine, self.host
        self.review = None
        self.ack.setChecked(False)
        if chain is None:
            chain = self.host.option("commit_after_apply") and not self.host.commits_elsewhere(
                review.repo.root
            )
        self._held = held if chain else ""
        self._chain = chain and not held
        self._wrote = str(review.repo.root)
        self._begin("apply")

        def work():
            applied = engine.apply(review, host.known_states(review.repo.root))
            try:
                plan = engine.commit_plan(applied.review or review) if applied.verified else None
            except Exception as exc:
                logging.getLogger("patch2repo").warning("Commit plan after apply: %s", exc)
                plan = None
            return applied, plan

        def done(result: tuple[Applied, CommitPlan | None]):
            applied, plan = result
            review = applied.review or checked
            self.review = review
            if applied.verified:
                host.remember_states(review)
            self._last_backup = applied.backup
            self._applied = True
            self._stage = "applied"
            self._plan = plan
            self._history_id = host.record_apply(self, review, applied.backup)
            self._show_commit_files(plan)
            if plan:
                self.commit_panel.set_target(self._target_name(), plan.branch, plan.upstream)
                self.commit_panel.show_problem(
                    plan.problem or "\n".join(plan.warnings), "error" if plan.problem else "warn"
                )
            self.diagnostics.appendPlainText(
                f"\n{applied.diagnostics}\nRecovery bundle: {applied.backup}"
            )
            if not applied.verified:
                self._status(
                    "Git reported success, but the result differs from the preview. Check the Log and the recovery copy.",
                    "warn",
                )
                self._chain_end(False)
                return
            count = len(review.patch.files)
            files = "file" if count == 1 else "files"
            message = f"Applied and verified: {count} {files} in {review.repo.root.name}."
            text = self.commit_panel.message().strip()
            if text and self.store.get("copy_commit_on_apply", True) is True:
                QApplication.clipboard().setText(text)
                message += " Commit message copied."
            if self._chain:
                self._status(message, "ok")
                self.commit(chained=True)
                return
            step = "Commit and push" if self.host.option("push_after_commit") else "Commit"
            if self.commits_elsewhere():
                message += " Commit and push it in your Git program."
                if self.host.option("close_after_apply"):
                    message += " This tab closes afterwards."
            elif self._held:
                message += f" Not committed, because {self._held}."
            else:
                message += (
                    f" Not committed yet: click {step} or use your Git client, then push here."
                )
            self._status(self._with_todo(message), "ok")
            self._chain_end(True)

        def failed(error):
            self._fail()
            text = str(error).splitlines()[0]
            untouched = isinstance(error, Outdated) or not isinstance(error, ApplyError)
            self.needs_new_review = isinstance(error, Outdated)
            if untouched:
                self._wrote = ""
            self._status(text, "error")
            self._chain_end(False)
            if untouched:
                self.review = checked
                self.revalidate("" if isinstance(error, Outdated) else text)

        checked = review
        return self._run(
            f"Applying to {review.repo.root.name}…",
            work,
            done,
            failed,
            kind="write",
            root=review.repo.root,
        )

    def _with_todo(self, message: str) -> str:
        """Remind about required to-do items from the report, such as a database script."""
        if not self.notes or not self.notes.required:
            return message
        first = next(item.text for item in self.notes.todo if item.level == "required")
        first = first.replace("`", "")
        more = self.notes.required - 1
        end = "" if message.rstrip().endswith((".", "!", "?")) else "."
        return f"{message.rstrip()}{end} To do: {first}" + (
            f" (+{more} more in Notes)" if more else ""
        )

    def commit(self, chained: bool = False, held: str | None = None):
        if not chained:
            self._chain = False
        if not self.can_commit():
            if chained or held is not None:
                self._chain_end(False)
            return False
        try:
            text = commit_message(self.commit_panel.message())
        except CommitError as exc:
            self.tabs.setCurrentIndex(TAB_COMMIT)
            self.commit_panel.editor.setFocus()
            self._status(f"{exc} The patch is applied. Committing is the next step.", "warn")
            self._chain_end(False)
            return False
        if not chained and held is None:
            return self._with_update_check("commit", lambda held: self.commit(held=held))
        self._held = held or ""
        review, engine, root = self.review, self.engine, self.review.repo.root
        self._begin("commit")

        def planned(plan: CommitPlan):
            self._plan = plan
            self._show_commit_files(plan)
            self.commit_panel.set_target(self._target_name(), plan.branch, plan.upstream)
            if plan.problem:
                self.commit_panel.show_problem(plan.problem, "error")
                self.tabs.setCurrentIndex(TAB_COMMIT)
                self._fail()
                self._status(plan.problem, "error")
                self._chain_end(False)
                return
            if plan.empty:
                self.commit_panel.show_problem(
                    "Nothing to commit. These files already match the last commit, "
                    "so they were probably committed somewhere else.",
                    "warn",
                )
                self._status(
                    "Nothing to commit. These files already match the last commit.", "warn"
                )
                self._chain_end(False)
                self.look_outside(force=True)
                return
            self.commit_panel.show_problem("\n".join(plan.warnings), "warn")
            if plan.warnings and not self._confirm_commit(plan):
                self._status("Commit cancelled. The patch stays applied.", "info")
                self._chain_end(False)
                return

            def work():
                result = engine.commit(review, text, plan)
                try:
                    return result, engine.unpushed(root, plan.branch)
                except (PatchError, OSError) as exc:
                    logging.getLogger("patch2repo").warning("Unpushed commits: %s", exc)
                    return result, (plan.upstream, 1)

            self._run(
                f"Committing {len(plan.paths)} files to {plan.branch}…",
                work,
                committed,
                failed,
                kind="write",
                root=root,
                files=False,
            )

        def committed(outcome: tuple[Committed, tuple[str, int]]):
            result, (upstream, self._ahead) = outcome
            self._plan = dataclasses.replace(self._plan, upstream=upstream)
            self._commit = result
            self._stage = "committed"
            self._wrote = str(root)
            self.diagnostics.appendPlainText(f"\n{result.output}")
            note = "" if result.clean else " A commit hook changed some files afterwards, see Log."
            self.commit_panel.show_result(f"Committed {result.short} on {result.branch}.")
            self.commit_panel.show_problem("")
            self.host.update_history(self._history_id, commit_id=result.oid, subject=result.subject)
            chained_push = self.host.option("push_after_commit") and not self._held
            if self._through and not self._held:
                chained_push = bool(upstream)
                if not upstream:
                    note += " The branch is not on a server yet, so it was not pushed."
            subject = result.subject.rstrip(".") + "." if note else result.subject
            message = f"Committed {result.short} on {result.branch}: {subject}{note}"
            if self._held:
                message = (
                    f"{message.rstrip('.')}. Not pushed, because {self._held}. "
                    "Pull in your Git program first."
                )
            elif not chained_push and self._has_unpushed():
                message = f"{message.rstrip('.')}. {self._push_hint()}"
            self._status(self._with_todo(message), "ok" if result.clean else "warn")
            if chained_push:
                self.push(chained=True)
                return
            self._chain_end(True)

        def failed(error):
            self._fail()
            self.commit_panel.show_problem(str(error), "error")
            self.tabs.setCurrentIndex(TAB_COMMIT)
            self._status(str(error).splitlines()[0], "error")
            self._chain_end(False)

        if chained and self._plan is not None:
            # just made by the apply, and the commit compares it once more before it writes
            planned(self._plan)
            return True
        return self._run(
            "Checking what will be committed…",
            lambda: engine.commit_plan(review),
            planned,
            failed,
            kind="read",
            root=root,
        )

    def _push_hint(self) -> str:
        if self.commits_elsewhere():
            return "Push it in your Git program or click Push."
        if self._ahead > 1:
            return f"Click Push to upload {self._ahead} commits."
        return "Click Push to upload it."

    def _mark_history(self) -> tuple | None:
        if not self.review:
            return None
        repo = self.review.repo
        return history_mark(
            repo.git_dir,
            repo.branch.decode("utf-8", "replace").strip(),
            self._plan.upstream if self._plan else "",
        )

    def look_outside(self, force: bool = False):
        """Notice a commit or push of the applied patch made in another program."""
        if self._looking or self.busy() or not self.engine or not self.review:
            return
        if not self._applied or self._stage not in ("applied", "committed"):
            return
        if not self.host.may_start(self, "read", str(self.review.repo.root)):
            return
        mark = self._mark_history()
        if not force and mark == self._history:
            return
        self._history = mark
        self._looking = True
        engine, review, stage = self.engine, self.review, self._stage
        job = Job(lambda: engine.progress(review, stage == "committed"), self)
        self._render_jobs.add(job)

        def finished():
            if job.abandoned:
                return
            self._render_jobs.discard(job)
            self._looking = False
            job.deleteLater()
            if self.busy() or self.review is not review or self._stage != stage:
                self._history = None
            elif job.error is not None:
                logging.getLogger("patch2repo").info("Look for commits: %s", job.error)
            else:
                self._take_progress(job.value)
            self.host.job_finished(self)

        job.finished.connect(finished)
        job.start()

    def looks_at(self, root: str) -> bool:
        return self._looking and same_root(self.review.repo.root if self.review else "", root)

    def _take_progress(self, progress: Progress):
        before = (self._stage, self._ahead)
        if self._plan:
            self._plan = dataclasses.replace(self._plan, upstream=progress.upstream)
        self._ahead = progress.ahead
        if progress.commit:
            self._commit, self._stage = progress.commit, "committed"
            self.commit_panel.show_problem("")
        elif progress.left and self._stage == "applied":
            files = "1 file is" if progress.left == 1 else f"{progress.left} files are"
            self._status(f"Partly committed. {files} still uncommitted. Click Commit for the rest.")
            self.host.update_history(
                self._history_id,
                commit_id=progress.commit.oid,
                subject=progress.commit.subject,
            )
        if self._stage == "committed" and progress.upstream and not progress.ahead:
            self._stage, self._push_failed = "pushed", False
            self.host.update_history(self._history_id, pushed=1)
        if (self._stage, self._ahead) != before and self._stage != "applied":
            commit = self._commit
            self.commit_panel.show_result(f"Committed {commit.short} on {commit.branch}.")
            message = f"Committed {commit.short} on {commit.branch}: {commit.subject.rstrip('.')}."
            if self._stage == "pushed":
                message += f" It is pushed to {progress.upstream}."
            elif self._has_unpushed():
                message += f" {self._push_hint()}"
            else:
                message += " Publish the branch once from your Git client to push it."
            self._status(self._with_todo(message), "ok")
        self._controls()
        self.host.progress_seen(self)

    def _confirm_commit(self, plan: CommitPlan) -> bool:
        answer = QMessageBox.question(
            self,
            "Commit anyway?",
            f"{self.title()} → {plan.branch}\n\n" + "\n\n".join(plan.warnings),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        return answer == QMessageBox.StandardButton.Yes

    def push(self, chained: bool = False):
        if self.busy() or self._commit is None:
            if chained:
                self._chain_end(False)
            return False
        engine, root = self.engine, Path(self.repos.currentData() or self.review.repo.root)
        branch = self._commit.branch
        self._begin("push")

        def pushed(result: Pushed):
            self._pushed = result
            self._push_failed = False
            self._ahead = 0
            self._stage = "pushed"
            self.host.update_history(self._history_id, pushed=1)
            self.diagnostics.appendPlainText(f"\n{result.output}")
            self.commit_panel.show_result(
                f"Committed {self._commit.short} on {result.branch} and pushed to {result.upstream}."
            )
            message = f"Pushed {result.branch} to {result.upstream}."
            if self.host.tab_count() == 1 and not (self.notes and self.notes.required):
                message += " Everything is done, you can close the window."
            self._status(self._with_todo(message), "ok")
            self._chain_end(True)

        def failed(error):
            self._fail()
            self._push_failed = True
            self.commit_panel.show_problem(str(error), "error")
            first = str(error).splitlines()[0]
            again = "" if "Pull in your Git program" in first else " Click Push to try again."
            self._status(first + again, "error")
            self._chain_end(False)

        return self._run(
            f"Pushing {self._commit.branch} to {self._plan.upstream}…"
            if self._plan and self._plan.upstream
            else f"Pushing {self._commit.branch}…",
            lambda: engine.push(root, branch),
            pushed,
            failed,
            kind="write",
            root=root,
            files=False,
        )

    def _chain_end(self, success: bool):
        self._chain = False
        self._through = False
        self._doing = ""
        self.apply_button.setMinimumWidth(0)
        wrote, self._wrote = self._wrote, ""
        self._history = self._mark_history()
        self._controls()
        if wrote:
            self.repository_written.emit(wrote)
        self.chain_finished.emit(success)

    # events

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.raw_button.setToolButtonStyle(
            Qt.ToolButtonStyle.ToolButtonTextBesideIcon
            if self.width() >= COMPACT_WIDTH
            else Qt.ToolButtonStyle.ToolButtonIconOnly
        )
        self._update_steps()
        self._fit_dock()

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
