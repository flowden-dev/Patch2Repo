"""The main window: a tab per patch, shared settings, batch apply and commit."""

from __future__ import annotations

import logging
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context
from dataclasses import dataclass
from itertools import count
from pathlib import Path

from PySide6.QtCore import QByteArray, QEvent, QSignalBlocker, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QDesktopServices, QIcon, QKeySequence
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QTabBar,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from . import __version__, icons
from .components import DropOverlay, EmptyState, app_pixmap, linked_options
from .engine import AlreadyUndone, Engine, read_recovery
from .git import Git
from .integration import (
    install_menu,
    installed_kinds,
    menu_state,
    normalize_kinds,
    prune_installations,
    uninstall_menu,
    update_menu,
)
from .jobs import Job, Writer
from .patch import Patch, PatchError
from .review import TAB_COMMIT, TAB_COMPARE, TAB_LOG, TAB_NOTES, TAB_SOURCE, ReviewTab
from .review import same_root as _same_root
from .sources import Expanded, Source, expand, is_patch_name, natural_key
from .storage import HistoryEntry, Store, path_key
from .theme import RESOURCES, C, code_family
from .updates import UpdateState
from .updates import check as check_updates

__all__ = [
    "KEYS",
    "MAX_TABS",
    "MainWindow",
    "TAB_COMMIT",
    "TAB_COMPARE",
    "TAB_LOG",
    "TAB_NOTES",
    "TAB_SOURCE",
    "natural_key",
]

MAX_TABS = 30
APP_NAME = "Patch2Repo"

KEYS = {
    "open": "Ctrl+O",
    "open_folder": "Ctrl+Shift+O",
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
    "raw_text": "Alt+M",
    "editor": "Ctrl+E",
    "reveal": "Ctrl+Shift+E",
    "copy_commit": "Ctrl+Shift+C",
    "confirm": "Alt+R",
    "declaration": "F12",
    "references": "Shift+F12",
    "remark": "Ctrl+M",
    "copy_remarks": "Ctrl+Shift+M",
    "cleanup": "Ctrl+Shift+K",
    "agent": "Ctrl+Shift+A",
    "edit_result": "F2",
    "save_edit": "Ctrl+S",
    "apply": "Ctrl+Return",
    "through": "Alt+Return",
    "undo": "Ctrl+Shift+Z",
    "finish": "Ctrl+Q",
    "history": "Ctrl+H",
    "apply_all": "Ctrl+Shift+Return",
    "next_tab": "Ctrl+Tab",
    "prev_tab": "Ctrl+Shift+Tab",
    "close_tab": "Ctrl+W",
    "help": "F1",
}
READY = "Ready. Open patches, drop them here, or right-click one in Explorer."
STILL_WORKING = "Still writing your changes. You can close this as soon as it is done."
WATCH_INTERVAL = 1500
UPDATE_MEMORY = 30.0
UPDATE_RECHECK = 120.0
OPTIONS = (
    ("confirm_when_reviewed", "Tick the review box for me when I have seen all changes", False),
    ("commit_after_apply", "Commit right after applying the patch", False),
    ("push_after_commit", "Push right after the commit", False),
    ("close_after_apply", "Close the tab when the patch is committed and pushed", False),
)


@dataclass
class HistoryNote:
    """A line of the history. Its number is known once it is saved."""

    id: int = 0


def short_name(name: str) -> str:
    stem = Path(name).stem
    return stem if stem and is_patch_name(name) else name


class MainWindow(QMainWindow):
    KEYS = KEYS

    def __init__(self, store: Store, initial: str | list[str] | None = None):
        super().__init__()
        self.store = store
        self.engine: Engine | None = None
        self.git_version = ""
        self._git_searched = False
        self.writer = Writer(self)
        self._job: Job | None = None
        self._job_vital = False
        self._retired: dict[Job, tuple[str, str]] = {}
        self._known_states: dict[str, dict[str, tuple[str, int]]] = {}
        self._loader: Job | None = None
        self._loads: deque[str] = deque()
        self._batch: dict | None = None
        self.raw_markdown = False
        self._closing_done = False
        self._options = {key: store.get(key, default) is True for key, _, default in OPTIONS}
        self._places = places if isinstance(places := store.get("places", {}), dict) else {}
        self._elsewhere = self._read_paths("commit_elsewhere")
        self._unchecked = self._read_paths("skip_update_check")
        self._update_states: dict[str, tuple[UpdateState, float]] = {}
        self._update_jobs: dict[str, Job] = {}
        self._tickets = count(1)
        self.asking = False
        self._close_warned = False
        self._waived: dict[tuple[str, str], str] = {}
        self.setWindowTitle(APP_NAME)
        icon = QIcon(str(RESOURCES / "app.ico"))
        icon.addFile(str(RESOURCES / "app.svg"))
        self.setWindowIcon(icon)
        self.resize(1440, 900)
        self.setMinimumSize(980, 640)
        self.setAcceptDrops(True)
        self._build()
        geometry = self.store.get("geometry")
        if isinstance(geometry, str):
            self.restoreGeometry(QByteArray.fromBase64(geometry.encode()))
        self._update_empty_state()
        self._update_chrome()
        self._watch = QTimer(self)
        self._watch.setInterval(WATCH_INTERVAL)
        self._watch.timeout.connect(self._look_outside)
        self._watch.start()
        QTimer.singleShot(0, lambda: self._initialize(initial))

    # construction

    def _build(self):
        self.options_menu = QMenu(self)
        self._through_action = QAction(
            icons.icon("upload", "signal"), "Apply, commit and push this patch", self
        )
        self._through_action.triggered.connect(self._on_tab("go_through"))
        self.options_menu.addAction(self._through_action)
        self.options_menu.addSeparator()
        self._option_actions = {}
        for key, label, _ in OPTIONS:
            action = QAction(label, self)
            action.setCheckable(True)
            action.setChecked(self._options[key])
            action.toggled.connect(lambda checked, key=key: self.set_option(key, checked))
            self.options_menu.addAction(action)
            self._option_actions[key] = action
        self.options_menu.addSeparator()
        self._updates_action = QAction("Check for updates before applying", self)
        self._updates_action.setCheckable(True)
        self._updates_action.triggered.connect(self._toggle_updates)
        self.options_menu.addAction(self._updates_action)
        self._elsewhere_action = QAction("Only apply here", self)
        self._elsewhere_action.setCheckable(True)
        self._elsewhere_action.triggered.connect(self._toggle_elsewhere)
        self.options_menu.addAction(self._elsewhere_action)
        self.options_menu.aboutToShow.connect(self._update_repo_actions)
        self.options_menu.addSeparator()
        more = self.options_menu.addAction(icons.icon("sliders"), "More in Settings…")
        more.triggered.connect(lambda: self.settings("Commit"))
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_header())
        self.stack = QStackedWidget()
        self.empty = EmptyState()
        self.empty.open_requested.connect(self.open_dialog)
        self.empty.folder_requested.connect(self.open_folder_dialog)
        self.empty.add_requested.connect(self.add_repo)
        self.stack.addWidget(self.empty)
        layout.addWidget(self.stack, 1)
        self.overlay = DropOverlay(root)
        self._build_actions()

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

    def _build_header(self):
        header = QWidget()
        header.setObjectName("header")
        row = QHBoxLayout(header)
        row.setContentsMargins(14, 0, 10, 0)
        row.setSpacing(10)
        logo = QLabel()
        logo.setPixmap(app_pixmap(26, self.devicePixelRatioF()))
        row.addWidget(logo)
        mark = QLabel(f'patch<span style="color:{C.SIGNAL}">2</span>repo')
        mark.setObjectName("wordmark")
        row.addWidget(mark)
        version = QLabel(__version__)
        version.setObjectName("version")
        row.addWidget(version, 0, Qt.AlignmentFlag.AlignVCenter)
        divider = QFrame()
        divider.setFrameShape(QFrame.Shape.VLine)
        divider.setStyleSheet(f"color: {C.LINE_STRONG};")
        divider.setFixedHeight(22)
        row.addSpacing(4)
        row.addWidget(divider)
        row.addSpacing(2)
        self.tab_bar = QTabBar()
        self.tab_bar.setObjectName("patches")
        self.tab_bar.setTabsClosable(True)
        self.tab_bar.setMovable(True)
        self.tab_bar.setExpanding(False)
        self.tab_bar.setDocumentMode(True)
        self.tab_bar.setUsesScrollButtons(True)
        self.tab_bar.setElideMode(Qt.TextElideMode.ElideMiddle)
        self.tab_bar.setIconSize(QSize(14, 14))
        self.tab_bar.setDrawBase(False)
        self.tab_bar.currentChanged.connect(self._current_changed)
        self.tab_bar.tabCloseRequested.connect(lambda index: self.close_tab(self._tab_at(index)))
        row.addWidget(self.tab_bar, 1, Qt.AlignmentFlag.AlignBottom)
        self.no_tabs = QLabel("")
        row.addWidget(self.no_tabs, 1)
        self.apply_all_button = QPushButton(icons.icon("bolt", "signal"), " Apply all")
        self.apply_all_button.setObjectName("batch")
        self.apply_all_button.clicked.connect(self.apply_all)
        self.commit_all_button = QPushButton(icons.icon("commit", "signal"), " Commit all")
        self.commit_all_button.setObjectName("batch")
        self.commit_all_button.clicked.connect(self.commit_all)
        self.push_all_button = QPushButton(icons.icon("upload", "signal"), " Push all")
        self.push_all_button.setObjectName("batch")
        self.push_all_button.clicked.connect(self.push_all)
        row.addWidget(self.apply_all_button)
        row.addWidget(self.commit_all_button)
        row.addWidget(self.push_all_button)
        self.open_button = self._tool(
            "folder-open",
            f"Open patches or a ZIP bundle · {KEYS['open']}",
            self.open_dialog,
            "text",
            "Open",
            "",
        )
        row.addWidget(self.open_button)
        self.history_button = self._tool(
            "history", f"History of applied patches · {KEYS['history']}", self.show_history
        )
        row.addWidget(self.history_button)
        self.settings_button = self._tool(
            "sliders", f"Settings · {KEYS['settings']}", lambda: self.settings()
        )
        row.addWidget(self.settings_button)
        self.menu_button = self._tool("menu", "More", None)
        self.menu_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        row.addWidget(self.menu_button)
        header.setFixedHeight(48)
        return header

    def _action(self, menu, label, shortcut, slot, icon_name=None):
        action = QAction(label, self)
        if shortcut:
            action.setShortcut(QKeySequence(shortcut))
            action.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        if icon_name:
            action.setIcon(icons.icon(icon_name))
        action.triggered.connect(slot)
        self.addAction(action)
        if menu is not None:
            menu.addAction(action)
        return action

    def _on_tab(self, name, *args):
        def call():
            tab = self.current_tab()
            if tab is not None:
                getattr(tab, name)(*args)

        return call

    def _on_tools(self, name):
        def call():
            tab = self.current_tab()
            if tab is not None:
                getattr(tab.tools, name)()

        return call

    def _ask_code(self, what: str):
        tab = self.current_tab()
        if tab is not None:
            tab.tools.ask(what)

    def _build_actions(self):
        menu = QMenu(self)
        self._action(menu, "Open patches or ZIP…", KEYS["open"], self.open_dialog, "folder-open")
        self._action(menu, "Open folder…", KEYS["open_folder"], self.open_folder_dialog, "folder")
        self._action(
            menu, "Save patch copy…", KEYS["save_copy"], self._on_tab("_save_copy"), "save"
        )
        self._action(menu, "Close patch", KEYS["close_tab"], self.close_current, "x")
        menu.addSeparator()
        self._action(menu, "Scan saved repositories", KEYS["scan"], self._on_tab("detect"), "scan")
        self._action(menu, "Check again", KEYS["check"], self._on_tab("check"), "shield-check")
        self._action(menu, "Add repository…", None, self.add_repo, "folder-plus")
        menu.addSeparator()
        self._action(
            menu,
            "Next change",
            KEYS["next_change"],
            self._on_tab("_step_change", 1),
            "chevron-down",
        )
        self._action(
            menu,
            "Previous change",
            KEYS["prev_change"],
            self._on_tab("_step_change", -1),
            "chevron-up",
        )
        self._action(
            menu, "Next file", KEYS["next_file"], self._on_tab("_step_file", 1), "chevrons-down"
        )
        self._action(
            menu, "Previous file", KEYS["prev_file"], self._on_tab("_step_file", -1), "chevrons-up"
        )
        self._action(
            menu, "Mark file reviewed", KEYS["mark"], self._on_tab("_toggle_mark"), "check-circle"
        )
        self._action(menu, "Find in code", KEYS["find"], self._on_tab("focus_find"), "search")
        self._action(menu, "Go to file", KEYS["goto_file"], self._on_tab("focus_filter"), "filter")
        self._action(
            menu,
            "Show spaces and tabs",
            KEYS["whitespace"],
            lambda: self.set_whitespace(not self.store.get("show_whitespace", False)),
            "pilcrow",
        )
        self._action(
            menu,
            "Raw Markdown text",
            KEYS["raw_text"],
            lambda: self.set_raw_markdown(not self.raw_markdown),
            "markdown",
        )
        self._action(
            menu, "Edit the result", KEYS["edit_result"], self._on_tab("edit_result"), "edit"
        )
        menu.addSeparator()
        self._action(
            menu,
            "Show declaration",
            KEYS["declaration"],
            lambda: self._ask_code("declaration"),
            "declaration",
        )
        self._action(
            menu,
            "Find references",
            KEYS["references"],
            lambda: self._ask_code("references"),
            "references",
        )
        self._action(
            menu,
            "Comment on this line",
            KEYS["remark"],
            self._on_tools("ask_remark"),
            "comment-plus",
        )
        self._action(
            menu,
            "Copy your comments",
            KEYS["copy_remarks"],
            self._on_tools("copy_remarks"),
            "comments",
        )
        self._action(
            menu,
            "Remove new code comments…",
            KEYS["cleanup"],
            self._on_tab("remove_comments"),
            "comment-off",
        )
        self._action(
            menu,
            "Copy a problem for Claude",
            KEYS["agent"],
            self._on_tab("copy_for_agent"),
            "agent",
        )
        menu.addSeparator()
        self._action(None, "Save edit into the patch", KEYS["save_edit"], self._on_tab("save_edit"))
        self._action(
            menu, "Open in editor", KEYS["editor"], self._on_tab("_open_in_editor"), "code"
        )
        self._action(
            menu, "Show in Explorer", KEYS["reveal"], self._on_tab("_reveal_file"), "folder-search"
        )
        menu.addSeparator()
        self._action(
            menu, "Copy commit message", KEYS["copy_commit"], self._on_tab("_copy_commit"), "commit"
        )
        self._action(menu, "Next step: apply, commit or push", KEYS["apply"], self.primary, "bolt")
        self._action(
            menu,
            "Apply, commit and push now",
            KEYS["through"],
            self._on_tab("go_through"),
            "upload",
        )
        self._action(menu, "Undo apply", KEYS["undo"], self._on_tab("undo_apply"), "undo")
        self._action(menu, "Apply all reviewed patches", None, self.apply_all, "layers")
        self._action(menu, "Commit all applied patches", None, self.commit_all, "commit")
        self._action(menu, "Push all committed patches", None, self.push_all, "upload")
        self._action(menu, "History", KEYS["history"], self.show_history, "history")
        self._action(menu, "Open recovery copies", None, self.open_backups, "lifebuoy")
        menu.addSeparator()
        self._action(menu, "Settings…", KEYS["settings"], lambda: self.settings(), "sliders")
        self._action(menu, "Keyboard shortcuts", KEYS["help"], self.help, "keyboard")
        self._action(menu, "About", None, self.about, "info")
        menu.addSeparator()
        self._action(menu, "Exit", None, self.close, "power")
        for i in range(5):
            self._action(None, f"Tab {i + 1}", f"Ctrl+{i + 1}", self._on_tab("set_page", i))
        self._action(None, "Confirm review", KEYS["confirm"], self._on_tab("toggle_ack"))
        self._action(None, "Apply (keypad)", "Ctrl+Enter", self.primary)
        self._action(None, "Apply and push (keypad)", "Alt+Enter", self._on_tab("go_through"))
        self._action(None, "Close patch or window", KEYS["finish"], lambda: self.finish())
        self._action(None, "All patches", KEYS["apply_all"], self.next_batch_step)
        self._action(None, "All patches (keypad)", "Ctrl+Shift+Enter", self.next_batch_step)
        self._action(None, "Next patch", KEYS["next_tab"], lambda: self._step_tab(1))
        self._action(None, "Previous patch", KEYS["prev_tab"], lambda: self._step_tab(-1))
        self._action(None, "Next patch", "Ctrl+PgDown", lambda: self._step_tab(1))
        self._action(None, "Previous patch", "Ctrl+PgUp", lambda: self._step_tab(-1))
        self.menu_button.setMenu(menu)

    # tabs

    def bring_to_front(self):
        """Show the window for a new request without undoing a maximized state."""
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        if not self.isVisible():
            self.showMaximized()
        self.raise_()
        self.activateWindow()

    def tabs(self) -> list[ReviewTab]:
        found = (self.tab_bar.tabData(i) for i in range(self.tab_bar.count()))
        return [tab for tab in found if tab is not None]

    def tab_count(self) -> int:
        return self.tab_bar.count()

    def _tab_at(self, index: int) -> ReviewTab | None:
        return self.tab_bar.tabData(index) if 0 <= index < self.tab_bar.count() else None

    def _index_of(self, tab) -> int:
        return next((i for i in range(self.tab_bar.count()) if self.tab_bar.tabData(i) is tab), -1)

    def current_tab(self) -> ReviewTab | None:
        return self._tab_at(self.tab_bar.currentIndex())

    def select_tab(self, tab):
        index = self._index_of(tab)
        if index >= 0:
            self.tab_bar.setCurrentIndex(index)

    def _step_tab(self, direction: int):
        count = self.tab_bar.count()
        if count > 1:
            self.tab_bar.setCurrentIndex((self.tab_bar.currentIndex() + direction) % count)

    def _current_changed(self, index: int):
        tab = self._tab_at(index)
        self.stack.setCurrentWidget(tab if tab is not None else self.empty)
        self._update_chrome()

    def _add_tab(self, source) -> ReviewTab:
        tab = ReviewTab(self, source)
        self.stack.addWidget(tab)
        with QSignalBlocker(self.tab_bar):
            index = self.tab_bar.addTab(short_name(source.name))
            self.tab_bar.setTabData(index, tab)
        if self.tab_bar.currentIndex() == index:
            self._current_changed(index)
        tab.changed.connect(lambda tab=tab: self._tab_changed(tab))
        tab.chain_finished.connect(lambda success, tab=tab: self._chain_finished(tab, success))
        tab.repository_written.connect(lambda root, tab=tab: self._repository_written(tab, root))
        self._tab_changed(tab)
        return tab

    def _tab_changed(self, tab):
        index = self._index_of(tab)
        if index < 0:
            return
        name, tone, words = tab.state()
        self.tab_bar.setTabIcon(index, icons.icon(name, tone, None))
        self.tab_bar.setTabText(index, short_name(tab.title()))
        target = tab.target()
        self.tab_bar.setTabToolTip(
            index,
            f"{tab.title()}: {words}\n{tab.source.location}"
            + (f"\nRepository: {target}" if target else ""),
        )
        if tab is self.current_tab():
            self._update_chrome()
        else:
            self._update_batch_buttons()
            current = self.current_tab()
            if current is not None:
                current.update_next_label()

    def _update_chrome(self):
        tab = self.current_tab()
        self.setWindowTitle(f"{tab.title()} - {APP_NAME}" if tab else APP_NAME)
        has_tabs = self.tab_bar.count() > 0
        self.tab_bar.setVisible(has_tabs)
        self.no_tabs.setVisible(not has_tabs)
        loading = self._job is not None or self._loader is not None
        for status in (self.empty.status, *(t.status for t in self.tabs())):
            status.set_loading(loading)
        if not loading and self.empty.status.working:
            self.empty.show_status(READY)
        for control in (self.open_button, self.empty.open_button, self.empty.folder_button):
            control.setEnabled(self._job is None)
        self.settings_button.setEnabled(self._job is None)
        self.empty.add_button.setEnabled(self._job is None and self.engine is not None)
        self._update_batch_buttons()

    def _update_batch_buttons(self):
        tabs = self.tabs()
        several = len(tabs) > 1
        ready = sum(t.ready_to_apply() for t in tabs)
        commits = sum(t.offers_commit() for t in tabs)
        pushes = [t.title() for t in tabs if t.can_push()]
        running = self._batch is not None or self._job is not None
        self.apply_all_button.setVisible(several and any(t.stage == "review" for t in tabs))
        self.commit_all_button.setVisible(several and bool(commits))
        self.push_all_button.setVisible(several and bool(pushes))
        self.push_all_button.setText(f" Push all  {len(pushes)}")
        self.push_all_button.setEnabled(bool(pushes) and not running)
        self.push_all_button.setToolTip(
            f"Push every committed patch · {KEYS['apply_all']}\n" + "\n".join(pushes[:10])
        )
        self.apply_all_button.setText(f" Apply all  {ready}" if ready else " Apply all")
        self.commit_all_button.setText(f" Commit all  {commits}" if commits else " Commit all")
        self.apply_all_button.setEnabled(bool(ready) and not running)
        self.commit_all_button.setEnabled(bool(commits) and not running)
        ready_names = [t.title() for t in tabs if t.ready_to_apply()]
        steps = "Apply"
        if self.option("commit_after_apply"):
            steps = (
                "Apply, commit and push" if self.option("push_after_commit") else "Apply and commit"
            )
        only = [t.title() for t in tabs if t.ready_to_apply() and t.commits_elsewhere()]
        self.apply_all_button.setToolTip(
            f"{steps} every reviewed patch in tab order · {KEYS['apply_all']}"
            + (
                "\nOnly applied: " + ", ".join(only[:10])
                if only and self.option("commit_after_apply")
                else ""
            )
            + ("\n" + "\n".join(ready_names[:10]) if ready_names else "")
        )
        self.commit_all_button.setToolTip(
            f"Commit every applied patch with its message · {KEYS['apply_all']}"
        )

    def close_current(self):
        tab = self.current_tab()
        if tab is not None:
            self.close_tab(tab)

    def close_tab(self, tab, done: bool = False) -> bool:
        if tab is None:
            return False
        if tab.must_finish():
            tab._status(STILL_WORKING, "warn")
            return False
        if not done and not tab.can_close():
            return False
        self._retire(tab.abandon())
        if self._batch and tab in self._batch["queue"]:
            self._batch["queue"].remove(tab)
        if self._batch and self._batch["active"] is tab:
            self._batch["active"] = None
        index = self._index_of(tab)
        if index >= 0:
            self.tab_bar.removeTab(index)
        self.stack.removeWidget(tab)
        tab.deleteLater()
        self.job_finished()
        if done and not self.tab_bar.count() and not self._loads and self._loader is None:
            self._closing_done = True
            QTimer.singleShot(0, self.close)
        return True

    def finish(self, tab=None):
        """The Close button: done with this patch, and with the window if it was the last one."""
        tab = tab or self.current_tab()
        if tab is None:
            self.close()
            return
        if self.close_tab(tab) and not self.tab_count():
            if not self._loads and self._loader is None:
                self.close()

    # history

    def record_apply(self, tab, review, backup) -> HistoryNote:
        patch = review.patch
        subject = tab.subject()
        entry = HistoryEntry(
            time.time(),
            patch.name,
            str(review.repo.root),
            title=subject.title,
            branch=subject.branch,
            files=tuple(change.path for change in patch.files),
            added=sum(change.added for change in patch.files),
            removed=sum(change.removed for change in patch.files),
            backup=str(backup),
        )
        note = HistoryNote()

        def save():
            note.id = self.store.add_history(entry)

        self.writer.add(save, lambda error: self._history_failed(tab, error))
        return note

    def recorded_applies(self, root, patch) -> list[tuple[int, Path]]:
        """Recovery copies that may belong to a patch that was opened again, newest first.
        Reads the whole history, so call it from a job."""
        try:
            self.writer.settle()
            entries = self.store.history()
        except Exception as exc:
            logging.getLogger("patch2repo").warning("History: %s", exc)
            return []
        return [
            (entry.id, Path(entry.backup))
            for entry in entries
            if entry.patch == patch.name and not entry.undone and _same_root(entry.repository, root)
        ][:5]

    def update_history(self, note: HistoryNote | int, **changes):
        if not note:
            return

        def save():
            number = note.id if isinstance(note, HistoryNote) else note
            if number:
                self.store.update_history(number, **changes)

        self.writer.add(save, lambda error: self._history_failed(self.current_tab(), error))

    @staticmethod
    def _history_failed(tab, error):
        logging.getLogger("patch2repo").warning("History: %s", error)
        if tab is not None:
            tab.diagnostics.appendPlainText(f"The history could not be saved: {error}")

    def show_history(self):
        from .history import HistoryDialog

        dialog = HistoryDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def open_entry(self, entry: HistoryEntry) -> str:
        """Open a patch from the history. Returns what went wrong, or nothing."""
        if not self.can_accept():
            return f"At most {MAX_TABS} patches can be open at once."
        try:
            patch = Patch.parse(read_recovery(Path(entry.backup)).patch, entry.patch)
        except (PatchError, OSError) as exc:
            return str(exc).splitlines()[0]
        source = Source(patch, None, f"history::{entry.id}", f"History › {entry.patch}")
        existing = next((t for t in self.tabs() if t.source.key == source.key), None)
        self.select_tab(existing or self._add_tab(source))
        return ""

    def undo_entry(self, entry: HistoryEntry, finished):
        """Undo an apply from the history. `finished` gets the problem, or an empty text."""
        backup = Path(entry.backup)
        tab = next((t for t in self.tabs() if t._last_backup == backup and t.can_undo()), None)
        if tab is not None:

            def ended(root):
                tab.repository_written.disconnect(ended)
                finished("")

            tab.repository_written.connect(ended)
            tab.undo_apply()
            if tab._job is not None:
                job = tab._job
                job.finished.connect(lambda: job.error and finished(str(job.error)))
            return
        if self.engine is None or self._job is not None or any(t.busy() for t in self.tabs()):
            finished("Wait until the running work is done.")
            return
        engine, root = self.engine, Path(entry.repository)

        def done(saved):
            self.forget_states(root, saved.paths)
            self.update_history(entry.id, undone=1)
            self._repository_written(None, str(root))
            finished("")

        def failed(error):
            if isinstance(error, AlreadyUndone):
                self.update_history(entry.id, undone=1)
            finished(str(error).splitlines()[0])

        self.stop_code_tools(str(root))
        self._run(f"Undoing {entry.patch}…", lambda: engine.undo(backup), done, failed)

    def changes_files(self, root) -> bool:
        """Something writes files of this repository right now. Commits and pushes do not."""
        return (self._job is not None and self._job_vital) or any(
            tab.changes_files() and _same_root(tab.target(), root) for tab in self.tabs()
        )

    def stop_code_tools(self, root: str):
        """Nothing may hold a file open while Git writes to the same repository."""
        for tab in self.tabs():
            if _same_root(tab.target(), root):
                tab.tools.stop()

    # shared state for tabs

    def option(self, key: str) -> bool:
        return self._options.get(key, False)

    def _read_paths(self, setting: str) -> dict[str, str]:
        saved = self.store.get(setting, [])
        paths = saved if isinstance(saved, list) else []
        return {path_key(path): path for path in paths if isinstance(path, str)}

    def elsewhere_repos(self) -> list[str]:
        return list(self._elsewhere.values())

    def commits_elsewhere(self, root) -> bool:
        """The user commits and pushes this repository in another program."""
        return bool(root) and path_key(root) in self._elsewhere

    def _choose_path(self, setting: str, current: dict, root, chosen: bool) -> dict | None:
        paths = {key: path for key, path in current.items() if key != path_key(root)}
        if chosen:
            paths[path_key(root)] = str(root)
        saved = self.save(lambda: self.store.set(setting, list(paths.values())))
        return paths if saved else None

    def set_commits_elsewhere(self, root, elsewhere: bool):
        paths = self._choose_path("commit_elsewhere", self._elsewhere, root, elsewhere)
        if paths is None:
            return
        self._elsewhere = paths
        for tab in self.tabs():
            tab._controls()
        self._update_batch_buttons()

    # updates from the server

    def unchecked_repos(self) -> list[str]:
        return list(self._unchecked.values())

    def checks_updates(self, root) -> bool:
        return bool(root) and path_key(root) not in self._unchecked

    def set_checks_updates(self, root, wanted: bool):
        paths = self._choose_path("skip_update_check", self._unchecked, root, not wanted)
        if paths is None:
            return
        self._unchecked = paths
        if wanted:
            self.look_for_updates(root, force=True)
        else:
            self._stop_update_check(root)
        for tab in self.tabs():
            tab._controls()

    def _toggle_updates(self, checked: bool):
        tab = self.current_tab()
        if tab is not None and tab.target():
            self.set_checks_updates(tab.target(), checked)

    def update_state(self, root) -> UpdateState | None:
        found = self._update_states.get(path_key(root)) if root else None
        return found[0] if found else None

    def update_running(self, root) -> bool:
        return bool(root) and path_key(root) in self._update_jobs

    def _stop_update_check(self, root):
        job = self._update_jobs.pop(path_key(root), None)
        if job is not None:
            job.token.cancel()
            self._retire([(job, "local", "")])

    def recent_update_state(self, root) -> UpdateState | None:
        """A result that still holds, so the server is not asked twice within moments."""
        found = self._update_states.get(path_key(root))
        if found is None:
            return None
        state, when = found
        if self._batch is not None and self._batch.get("checked"):
            return state
        young = time.monotonic() - when < UPDATE_MEMORY
        return state if young and state.status == "current" and state.unchanged() else None

    def store_update_state(self, state: UpdateState):
        key = path_key(state.root)
        self._update_states[key] = (state, time.monotonic())
        if state.status != "failed" and self._waived.get(("apply", key)) == "failed":
            del self._waived["apply", key]
        for tab in self.tabs():
            if path_key(tab.target() or "") == key:
                tab.updates_changed(state)

    def look_for_updates(self, root, force=False, prompts=False, returning=False):
        """Ask the server in the background. Quiet: a problem only shows on the button."""
        key = path_key(root)
        if self.engine is None or not self.checks_updates(root) or key in self._update_jobs:
            return
        found = self._update_states.get(key)
        started = time.monotonic()
        if not force and found and started - found[1] < UPDATE_MEMORY and found[0].unchanged():
            QTimer.singleShot(0, lambda: self._show_update_state(key))
            return
        engine = self.engine
        job = Job(lambda: check_updates(engine, Path(root), prompts), self)
        self._update_jobs[key] = job

        def finished():
            if job.abandoned:
                return
            self._update_jobs.pop(key, None)
            job.deleteLater()
            before = self._update_states.get(key)
            if job.error is not None:
                logging.getLogger("patch2repo").warning("Update check: %s", job.error)
            elif before is None or before[1] <= started:
                self.store_update_state(job.value)
                if returning and before and before[0].head != job.value.head:
                    self._repository_written(None, str(root))
            for tab in self.tabs():
                tab._controls()

        job.finished.connect(finished)
        for tab in self.tabs():
            tab._controls()
        job.start()

    def _show_update_state(self, key: str):
        found = self._update_states.get(key)
        for tab in self.tabs() if found else ():
            if path_key(tab.target() or "") == key:
                tab.updates_changed(found[0])

    def _recheck_updates(self):
        """Look again after the window comes back, when something happened or time passed."""
        now = time.monotonic()
        for root in {tab.target() for tab in self.tabs() if tab.shows_updates()}:
            found = self._update_states.get(path_key(root))
            if found and (now - found[1] > UPDATE_RECHECK or not found[0].unchanged()):
                self.look_for_updates(root, force=True, returning=True)

    def waive_update(self, kind: str, state: UpdateState):
        """Go on without this update. Asked again only when the server has something newer."""
        self._waived[kind, path_key(state.root)] = state.tip or "failed"

    def update_waived(self, kind: str, state: UpdateState) -> bool:
        return self._waived.get((kind, path_key(state.root))) == (state.tip or "failed")

    def update_decision(self, root) -> str:
        batch = self._batch
        return batch["decisions"].get(path_key(root), "") if batch else ""

    def repository_updated(self, tab, state: UpdateState):
        self.store_update_state(state.installed())
        self._repository_written(tab, str(state.root))

    def ask_update(self, kind: str, items: list) -> tuple[str, bool]:
        """The user's choice (update, skip, retry or cancel), and whether to stop checking."""
        from .dialogs import UpdateDialog

        dialog = UpdateDialog(self, kind, items)
        self.asking = True
        try:
            dialog.exec()
        finally:
            self.asking = False
        answer = dialog.choice, dialog.stops_checking()
        dialog.deleteLater()
        return answer

    def next_ticket(self) -> int:
        """Patches for one repository are applied in the order they were started."""
        return next(self._tickets)

    def explain_update(self, state: UpdateState):
        from .dialogs import describe_update

        QMessageBox.information(self, f"{state.name} and its server", describe_update(state))

    def _toggle_elsewhere(self, checked: bool):
        tab = self.current_tab()
        if tab is not None and tab.target():
            self.set_commits_elsewhere(tab.target(), checked)

    def _update_repo_actions(self):
        tab = self.current_tab()
        self._through_action.setText(f"Apply, commit and push this patch\t{KEYS['through']}")
        self._through_action.setEnabled(tab is not None and tab.can_go_through())
        root = tab.target() if tab is not None else ""
        name = Path(root).name.replace("&", "&&") if root else "this repository"
        self._updates_action.setText(f"Check {name} for updates before applying")
        self._updates_action.setEnabled(bool(root))
        self._updates_action.setChecked(self.checks_updates(root))
        self._elsewhere_action.setText(f"Only apply in {name}, commit and push elsewhere")
        self._elsewhere_action.setEnabled(bool(root))
        self._elsewhere_action.setChecked(self.commits_elsewhere(root))

    def set_option(self, key: str, value: bool):
        if self._options.get(key) == value:
            return
        changes = {key: value, **linked_options(key, value, self._options)}
        if not self.save(lambda: self.store.set_many(changes)):
            action = self._option_actions[key]
            action.blockSignals(True)
            action.setChecked(not value)
            action.blockSignals(False)
            return
        for name, state in changes.items():
            self._options[name] = state
            self._option_actions[name].blockSignals(True)
            self._option_actions[name].setChecked(state)
            self._option_actions[name].blockSignals(False)
        for tab in self.tabs():
            tab._controls()
            tab.confirm_if_reviewed()
        self._update_batch_buttons()

    def apply_view_settings(self, tab):
        tab.set_code_font(self.store.get("font_size", 11), code_family(self.store.get("code_font")))
        tab.show_whitespace(self.store.get("show_whitespace", False) is True)
        tab.show_raw_markdown(self.raw_markdown)

    def set_raw_markdown(self, raw: bool):
        """Shared by all tabs until the app closes. Every start shows formatted Markdown."""
        self.raw_markdown = bool(raw)
        for tab in self.tabs():
            tab.show_raw_markdown(self.raw_markdown)

    def set_whitespace(self, visible: bool):
        visible = bool(visible)
        for tab in self.tabs():
            tab.show_whitespace(visible)
        self.save(lambda: self.store.set("show_whitespace", visible))

    def saved_repos(self) -> list[str]:
        try:
            return self.store.repos()
        except Exception as exc:
            self._status(f"Saved repositories could not be read: {exc}", "error")
            return []

    def save(self, action) -> bool:
        try:
            action()
            return True
        except Exception as exc:
            self._save_failed(exc)
            return False

    def save_later(self, action):
        """Like save, for things nobody waits for."""
        self.writer.add(action, self._save_failed)

    def place(self, name: str, count: int = 4) -> tuple[int, ...] | None:
        """Position and size of a small window, as the user left it."""
        numbers = self._places.get(name)
        if isinstance(numbers, list) and len(numbers) == count:
            if all(type(number) is int and abs(number) < 100_000 for number in numbers):
                return tuple(numbers)
        return None

    def keep_place(self, name: str, numbers: list[int]):
        if self._places.get(name) != numbers:
            self._places[name] = numbers
            places = dict(self._places)
            self.writer.add(
                lambda: self.store.set("places", places),
                lambda error: logging.getLogger("patch2repo").warning("Window place: %s", error),
            )

    def _save_failed(self, error):
        tab = self.current_tab()
        if tab is not None:
            tab.diagnostics.appendPlainText(f"Preferences could not be saved: {error}")
        self._status(f"Preferences could not be saved: {error}", "error")
        QMessageBox.warning(self, "Preferences could not be saved", str(error))

    def git_missing(self) -> bool:
        return self.engine is None and self._git_searched

    def window_busy(self) -> bool:
        return self._job is not None

    def repos_changed(self, source=None):
        for tab in self.tabs():
            if tab is not source:
                tab.refresh_repos()
        self._update_empty_state()

    def _status(self, text, tone="info"):
        tab = self.current_tab()
        if tab is not None:
            tab._status(text, tone)
        else:
            self.empty.show_status(text, tone)

    def idle(self) -> bool:
        return (
            self._job is None
            and self._loader is None
            and self._batch is None
            and not self._loads
            and not self._update_jobs
            and not self.writer.busy
            and all(tab.idle() for tab in self.tabs())
        )

    # coordination between tabs

    def may_start(self, tab, kind: str, root: str) -> bool:
        """Writes run alone per repository, so a push here does not hold up an apply elsewhere.
        Scans read every repository and wait for all writes."""
        if self._job is not None:
            return False
        if kind == "local":
            return True
        if kind == "write" and any(
            scope == "scan" or _same_root(place, root) for scope, place in self._retired.values()
        ):
            return False
        for other in self.tabs():
            if other is tab:
                continue
            if kind == "write" and other.looks_at(root):
                return False
            if (
                (kind in ("check", "write") or getattr(tab, "_doing", ""))
                and other.waits_before(tab)
                and _same_root(other.target(), root)
            ):
                return False
            scope = other.job_scope()
            if scope is None or scope[0] == "local":
                continue
            other_kind, other_root = scope
            if kind == "write":
                if other_kind == "scan" or (
                    other_kind != "check"
                    and (not root or not other_root or _same_root(other_root, root))
                ):
                    return False
            elif kind == "scan":
                if other_kind == "write":
                    return False
            elif other_kind == "check":
                continue
            elif other_kind == "write" and (not root or _same_root(other_root, root)):
                return False
        return True

    def retire(self, job: Job):
        """Take over a cancelled read of a window that closes."""
        self._retire([(job, "read", "")])

    def _retire(self, jobs):
        """Let cancelled reads end in the background, detached from their closed tab."""
        for job, kind, root in jobs:

            def finished(job=job):
                if self._retired.pop(job, None) is not None:
                    job.deleteLater()
                    self.job_finished()

            self._retired[job] = (kind, root)
            job.setParent(self)
            job.finished.connect(finished)
            if job.isFinished():
                finished()

    def known_states(self, root) -> dict[str, tuple[str, int]]:
        """Files as the patches applied from this window left them."""
        return dict(self._known_states.get(path_key(root), {}))

    def remember_states(self, review):
        states = self._known_states.setdefault(path_key(review.repo.root), {})
        states.update({state.path: (state.digest, state.mode) for state in review.after})

    def forget_states(self, root, paths):
        """After an undo the files are not as the patch left them any more."""
        states = self._known_states.get(path_key(root), {})
        for path in paths:
            states.pop(path, None)

    def job_finished(self, tab=None):
        for other in self.tabs():
            if other._pending is not None:
                other.resume()
        self._update_chrome()
        if self._batch is not None and self._batch.get("active") is None:
            QTimer.singleShot(0, self._batch_next)

    def _repository_written(self, writer, root: str):
        for tab in self.tabs():
            if tab is writer:
                continue
            if tab._applied:
                if tab.review is not None and _same_root(tab.review.repo.root, root):
                    tab.look_outside(force=True)
                continue
            if tab.review is not None and _same_root(tab.review.repo.root, root):
                tab.revalidate()
            elif tab.review is None and tab._needs_target:
                tab.revalidate()

    def earlier_open_patch(self, tab) -> str:
        for other in self.tabs():
            if other is tab:
                return ""
            if not other._applied:
                return other.title()
        return ""

    def next_patch(self, tab):
        """The patch to continue with once every file of this one is reviewed."""
        tabs = self.tabs()
        if tab not in tabs or not tab.all_reviewed():
            return None
        start = tabs.index(tab)
        return next(
            (
                other
                for other in tabs[start + 1 :] + tabs[:start]
                if other.review and not other._applied and not other.all_reviewed()
            ),
            None,
        )

    def continue_review(self, tab) -> bool:
        """The next step past the last change of a reviewed patch opens the next patch."""
        other = self.next_patch(tab)
        if other is None:
            return False
        self.select_tab(other)
        other.start_review()
        other._status(f"{tab.title()} is reviewed. Continuing here.", "info")
        return True

    # batch apply and commit

    def primary(self):
        tab = self.current_tab()
        if tab is not None:
            tab.primary()

    def next_batch_step(self):
        tabs = self.tabs()
        if any(t.ready_to_apply() for t in tabs):
            self.apply_all()
        elif any(t.offers_commit() for t in tabs):
            self.commit_all()
        elif any(t.can_push() for t in tabs):
            self.push_all()
        else:
            self._status(
                "Nothing to do for all patches yet. Review a patch and tick I have reviewed the changes.",
                "warn",
            )

    def apply_all(self):
        self._check_batch("apply", [t for t in self.tabs() if t.ready_to_apply()])

    def commit_all(self):
        self._check_batch("commit", [t for t in self.tabs() if t.offers_commit()])

    def push_all(self):
        self._start_batch("push", [t for t in self.tabs() if t.can_push()])

    def _check_batch(self, kind: str, tabs: list):
        """Ask the server about every repository first, so there is one question at most."""
        if self._batch is not None or self._job is not None:
            return
        roots = {}
        for tab in tabs:
            root = tab.review.repo.root
            if self.checks_updates(root):
                roots[path_key(root)] = root
        due = [root for root in roots.values() if self.recent_update_state(root) is None]
        if not due:
            self._start_batch(kind, tabs, checked=bool(roots))
            return
        engine = self.engine

        def work():
            with ThreadPoolExecutor(max_workers=4) as pool:
                jobs = [
                    pool.submit(copy_context().run, check_updates, engine, root, True)
                    for root in due
                ]
                return [job.result() for job in jobs]

        def done(states):
            for state in states:
                self.store_update_state(state)
            tab = self.current_tab()
            if tab is not None and tab.status.working:
                tab._status("Checked for updates.")
            self._decide_batch(kind, tabs, [self.update_state(root) for root in roots.values()])

        noun = "repository" if len(due) == 1 else "repositories"
        self._status(f"Checking {len(due)} {noun} for updates…", "busy")
        self._run("Checking for updates…", work, done, vital=False)

    def _decide_batch(self, kind: str, tabs: list, states: list):
        if self.asking:
            QTimer.singleShot(100, lambda: self._decide_batch(kind, tabs, states))
            return
        asked = ("behind",) if kind == "commit" else ("behind", "diverged", "failed")
        open_questions = [
            s for s in states if s.status in asked and not self.update_waived(kind, s)
        ]
        choice, stop = "", False
        if open_questions:
            items = []
            for state in open_questions:
                touched = set()
                for tab in tabs:
                    if _same_root(tab.review.repo.root, state.root):
                        touched |= state.paths & set(tab.patch.paths)
                items.append((state, "", sorted(touched)))
            choice, stop = self.ask_update(kind, items)
        if choice == "cancel":
            self._status("Nothing was applied." if kind == "apply" else "Nothing was committed.")
            return
        if choice == "retry":
            for state in open_questions:
                self._update_states.pop(path_key(state.root), None)
            QTimer.singleShot(0, lambda: self._check_batch(kind, tabs))
            return
        decisions = {path_key(state.root): choice for state in open_questions}
        self._start_batch(kind, [t for t in tabs if t in self.tabs()], decisions, checked=True)
        if stop:
            self.set_checks_updates(open_questions[0].root, False)

    def _start_batch(self, kind: str, tabs: list, decisions=None, checked: bool = False):
        if self._batch is not None or self._job is not None:
            return
        if not tabs:
            self._status(
                "Nothing to apply. Review a patch and tick I have reviewed the changes first."
                if kind == "apply"
                else "Nothing to commit. Apply a patch first."
                if kind == "commit"
                else "Nothing to push. Commit a patch first.",
                "warn",
            )
            return
        self._batch = {
            "kind": kind,
            "decisions": decisions or {},
            "checked": checked,
            "queue": deque(tabs),
            "active": None,
            "done": [],
            "skipped": [],
            "failed": [],
            "total": len(tabs),
        }
        self._update_batch_buttons()
        self._batch_next()

    def _batch_next(self):
        batch = self._batch
        if batch is None or batch["active"] is not None:
            return
        while batch["queue"]:
            tab = batch["queue"][0]
            if tab not in self.tabs():
                batch["queue"].popleft()
                continue
            if tab.busy():
                return
            batch["queue"].popleft()
            self.select_tab(tab)
            if batch["kind"] == "apply" and not tab.ready_to_apply():
                batch["skipped"].append(tab.title())
                continue
            if batch["kind"] == "commit" and not tab.can_commit():
                batch["skipped"].append(tab.title())
                continue
            if batch["kind"] == "push" and not tab.can_push():
                # a push of the same branch from another tab already took its commit along
                if tab.stage == "pushed":
                    batch["done"].append(tab)
                continue
            batch["active"] = tab
            started = getattr(tab, batch["kind"])()
            if self._batch is not batch or batch["active"] is not tab:
                return
            if not started:
                batch["active"] = None
                batch["skipped"].append(tab.title())
                continue
            return
        self._finish_batch()

    def _finish_batch(self, stopped=None, reason: str = ""):
        batch, self._batch = self._batch, None
        if batch is None:
            return
        verb = {"apply": "Applied", "commit": "Committed", "push": "Pushed"}[batch["kind"]]
        done = len(batch["done"])
        noun = "patch" if done == 1 else "patches"
        message = f"{verb} {done} {noun}."
        tone = "ok"
        if any(t.offers_commit() for t in batch["done"]):
            message += " Not committed yet: click Commit all to finish."
        elif any(t.can_push() for t in batch["done"]):
            message += " Click Push all to upload them."
        outside = sum(t.can_commit() and t.commits_elsewhere() for t in batch["done"])
        if outside:
            message += f" {outside} to commit and push in your Git program."
        if batch["failed"]:
            stopped = batch["failed"][0]
            names = ", ".join(t.title() for t in batch["failed"][:5])
            message = f"{verb} {done} of {batch['total']}. Failed: {names}"
        elif stopped is not None:
            left = len(batch["queue"])
            message = f"{verb} {done} of {batch['total']}. Stopped at {stopped.title()}: {reason}"
            if left:
                message += f" {left} more not started."
            tone = "warn"
        if batch["skipped"]:
            message += " Skipped, review again: " + ", ".join(batch["skipped"][:5])
            tone = "warn"
        tab = stopped or self.current_tab()
        if tab is not None and tab in self.tabs():
            self.select_tab(tab)
            if stopped is None:
                tab._status(tab._with_todo(message), tone)
            else:
                tab.diagnostics.appendPlainText(message)
        self._update_batch_buttons()
        self._close_finished(batch["done"])
        if stopped is None and not batch["skipped"]:
            self._show_left_to_do(batch["done"])

    def _chain_finished(self, tab, success: bool):
        self._close_warned = False
        batch = self._batch
        if batch is not None and batch["active"] is tab:
            batch["active"] = None
            if success or batch["kind"] == "push":
                batch["done" if success else "failed"].append(tab)
                QTimer.singleShot(0, self._batch_next)
            elif batch["kind"] == "apply" and tab.needs_new_review:
                batch["skipped"].append(tab.title())
                QTimer.singleShot(0, self._batch_next)
            else:
                reason = tab.status.label.text().split("\n")[0]
                self._finish_batch(tab, reason)
            return
        if success and batch is None:
            self._close_finished([tab])
            self._show_left_to_do([tab])

    def progress_seen(self, tab):
        """A tab noticed a commit or push made elsewhere."""
        self._update_chrome()
        if self._batch is None:
            self._close_finished([tab])
            self._show_left_to_do([tab])

    def _look_outside(self, force: bool = False):
        if self._job is None:
            for tab in self.tabs():
                tab.look_outside(force)

    def _close_finished(self, tabs):
        if not self.option("close_after_apply"):
            return
        for tab in tabs:
            if (
                tab in self.tabs()
                and tab.finished()
                and not tab.busy()
                and tab.status.tone in ("ok", "info")
                and not self._holds_reminder(tab)
            ):
                self.close_tab(tab, done=True)

    def _show_left_to_do(self, tabs):
        """Show what is left to do without a click, once no patch of the report is open."""

        def through(tab) -> bool:
            return tab.finished() or (tab.stage == "applied" and tab.commits_elsewhere())

        for tab in reversed(tabs):
            if tab not in self.tabs() or not tab.notes or not tab.notes.required:
                continue
            related = [t for t in self.tabs() if t.notes and t.notes.todo == tab.notes.todo]
            if all(through(t) for t in related):
                self.select_tab(tab)
                tab.show_left_to_do()
                return

    def _holds_reminder(self, tab) -> bool:
        """The last open patch of a report with required to-do items stays open to show them."""
        if not tab.notes or not tab.notes.required:
            return False
        return not any(
            other is not tab and other.notes and other.notes.todo == tab.notes.todo
            for other in self.tabs()
        )

    # opening

    def _initialize(self, initial=None):
        paths = [initial] if isinstance(initial, str) else list(initial or [])
        for path in paths:
            self.open_path(path)

        def start():
            git = Git(self.store.get("git", ""))
            version = git.run(None, "--version").stdout.decode("utf-8", "replace").strip()
            return Engine(git, self.store.folder), version

        def ready(result):
            self.engine, self.git_version = result
            self._git_searched = True
            message = READY
            tone = "info"
            if self.store.recovered:
                message = (
                    f"The settings file was damaged and has been set aside as {self.store.recovered.name}. "
                    "Saved repositories need to be added again."
                )
                tone = "warn"
            elif self.store.migration_error:
                message, tone = self.store.migration_error, "warn"
            elif self.store.migrated:
                message = (
                    "Patch to Repo is now Patch2Repo. Your settings, repositories and recovery "
                    "copies moved to the new data folder."
                )
            # an error from opening a patch meanwhile matters more than a greeting
            greeting = self._loader is None and self.empty.status.tone not in ("warn", "error")
            if not self.tabs() and (tone == "warn" or greeting):
                self.empty.show_status(message, tone)
            self._update_empty_state()
            for tab in self.tabs():
                tab.engine_ready()

        def failed(error):
            self._git_searched = True
            self.empty.show_status(str(error).splitlines()[0], "error")
            self._update_empty_state()
            for tab in self.tabs():
                tab._status(
                    "Patch loaded. Git was not found. Set its location in Settings.", "warn"
                )
                tab.tabs.setCurrentIndex(TAB_SOURCE)

        self._run("Looking for Git…", start, ready, failed, vital=False)

    def _run(self, message, work, success, failure=None, vital=True):
        if self._job is not None:
            return
        job = Job(work, self)
        self._job, self._job_vital = job, vital
        if not self.tabs():
            self.empty.show_status(message, "busy")

        def finished():
            if job.abandoned:
                return
            self._job = None
            if job.error is not None:
                logging.getLogger("patch2repo").error(
                    "Window operation: %s\n%s", job.error, job.trace
                )
                if failure:
                    failure(job.error)
                else:
                    self._status(str(job.error).splitlines()[0], "error")
            else:
                success(job.value)
            job.deleteLater()
            for tab in self.tabs():
                tab._controls()
            self.job_finished(None)

        job.finished.connect(finished)
        self._update_chrome()
        for tab in self.tabs():
            tab._controls()
        job.start()

    def _update_empty_state(self):
        repos = len(self.saved_repos())
        git = self.git_version or ("Git not found" if self.git_missing() else "")
        noun = "repository" if repos == 1 else "repositories"
        self.empty.facts.setText(f"{git}    {repos} saved {noun}".strip())

    def open_dialog(self):
        if self._job is not None:
            return
        tab = self.current_tab()
        start = str(tab.source.folder) if tab and tab.source.folder else ""
        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "Open patches",
            start,
            "Patches and ZIP bundles (*.patch *.diff *.mpatch *.zip);;All files (*)",
        )
        self.open_paths(paths)

    def open_folder_dialog(self):
        if self._job is not None:
            return
        folder = QFileDialog.getExistingDirectory(self, "Open a folder with patches")
        if folder:
            self.open_path(folder)

    def can_accept(self) -> bool:
        return self.tab_count() + len(self._loads) < MAX_TABS

    def enqueue(self, path):
        self.open_path(path)

    def open_paths(self, paths):
        for path in paths or ():
            self.open_path(path)

    def open_path(self, path):
        if not path:
            return
        self._loads.append(str(path))
        self._load_next()

    def _load_next(self):
        if self._loader is not None or not self._loads:
            self._update_chrome()
            return
        path = Path(self._loads.popleft())
        job = Job(lambda: expand(path), self)
        self._loader = job
        if not self.tabs():
            self.empty.show_status(f"Opening {path.name}…", "busy")

        def finished():
            if job.abandoned:
                return
            if job.error is not None:
                message = str(job.error).splitlines()[0]
                logging.getLogger("patch2repo").warning("Open %s: %s", path, job.error)
                self._status(message, "error")
                self._loaded(job)
            else:
                self._open_each(job, self._opened(job.value, path))

        job.finished.connect(finished)
        self._update_chrome()
        job.start()

    def _loaded(self, job: Job):
        self._loader = None
        job.deleteLater()
        self._load_next()

    def _open_each(self, job: Job, steps):
        """Building a tab takes a moment, so the window gets a turn between two of them."""
        if job.abandoned:
            return
        if next(steps, None) is None:
            self._loaded(job)
        else:
            QTimer.singleShot(0, lambda: self._open_each(job, steps))

    def _opened(self, expanded: Expanded, path: Path):
        """Opens one patch per step."""
        first = None
        skipped = 0
        for source in expanded.sources:
            tab = next(
                (t for t in self.tabs() if t.source.key == source.key and not t.finished()), None
            )
            known = tab is not None
            if not known and self.tab_count() >= MAX_TABS:
                skipped += 1
                continue
            tab = tab or self._add_tab(source)
            if first is None:
                first = tab
                self.select_tab(tab)
            if not known:
                yield True
        if self._index_of(first) >= 0:
            for warning in expanded.warnings:
                first.diagnostics.appendPlainText(warning)
            note = ""
            if expanded.warnings:
                note = expanded.warnings[0]
            if skipped:
                note = f"{skipped} patches were not opened. At most {MAX_TABS} can be open at once."
            if note:
                first._status(note, "warn")
            elif len(expanded.sources) > 1 and first.status.tone not in ("warn", "error"):
                first.diagnostics.appendPlainText(
                    f"Opened {len(expanded.sources)} patches from {path.name}."
                )
        self._update_chrome()

    def add_repo(self):
        tab = self.current_tab()
        if tab is not None:
            tab.add_repo()
            return
        if self._job is not None:
            return
        folder = QFileDialog.getExistingDirectory(self, "Add repository")
        if not folder:
            return
        if not self.engine:
            self._status("Git was not found. Set its location in Settings first.", "warn")
            return
        engine = self.engine

        def done(repo):
            if self.save(lambda: self.store.remember(repo.root)):
                self._status(f"Saved {repo.root}", "ok")
                self.repos_changed()

        self._run(
            "Checking repository…", lambda: engine.repo_state(Path(folder)), done, vital=False
        )

    def open_backups(self):
        folder = self.store.folder / "backups"
        if folder.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
        else:
            QMessageBox.information(
                self,
                "Recovery copies",
                "A recovery ZIP is saved here before each apply. Nothing has been applied yet.",
            )

    def open_data_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.store.folder)))

    # settings and dialogs

    def integration_state(self) -> tuple[str, str]:
        return menu_state()

    def menu_kinds(self) -> tuple[str, ...]:
        installed = installed_kinds()
        if installed:
            return installed
        return normalize_kinds(self.store.get("menu_kinds", ["files", "archives", "folders"]))

    def settings(self, page: str = ""):
        if self._job is not None or any(tab.busy() for tab in self.tabs()):
            self._status("Wait for running checks to finish, then open Settings.", "warn")
            return
        from .dialogs import SettingsDialog

        dialog = SettingsDialog(self, page)
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        values = dialog.values()
        dialog.deleteLater()
        if not accepted:
            return
        menu_before = installed_kinds() if menu_state()[0] in ("installed", "broken") else ()

        def save_settings():
            from .desktop import resolve_editor as check_editor

            if values["editor"] == "custom":
                check_editor("custom", values["editor_command"])
            git = Git(values["git"])
            version = git.run(None, "--version").stdout.decode("utf-8", "replace").strip()
            stored = {**values, "git": git.executable}
            self.store.set_many(stored)
            warnings = []
            kinds = normalize_kinds(values["menu_kinds"])
            if menu_before and kinds != tuple(menu_before):
                try:
                    update_menu(self.store.folder, kinds)
                except OSError as exc:
                    warnings.append(f"The Explorer menu could not be changed: {exc}")
            return git, version, warnings

        def done(result):
            git, self.git_version, warnings = result
            self.engine = Engine(git, self.store.folder)
            self._git_searched = True
            self._elsewhere = self._read_paths("commit_elsewhere")
            self._unchecked = self._read_paths("skip_update_check")
            for root in self.unchecked_repos():
                self._stop_update_check(root)
            for key, _, default in OPTIONS:
                self._options[key] = values.get(key, default) is True
                action = self._option_actions[key]
                action.blockSignals(True)
                action.setChecked(self._options[key])
                action.blockSignals(False)
            for tab in self.tabs():
                self.apply_view_settings(tab)
                tab.invalidate_for_settings()
                tab._controls()
            if warnings:
                self._status(" ".join(warnings), "warn")
            elif not self.tabs():
                self._status("Settings saved.", "ok")
            self._update_empty_state()

        self._run("Validating and saving settings…", save_settings, done)

    def _forget_repos(self, paths) -> bool:
        def forget():
            for path in paths:
                self.store.forget(path)
            self.store.set("commit_elsewhere", list(kept.values()))
            self.store.set("skip_update_check", list(unchecked.values()))

        gone = {path_key(path) for path in paths}
        kept = {key: path for key, path in self._elsewhere.items() if key not in gone}
        unchecked = {key: path for key, path in self._unchecked.items() if key not in gone}
        if not self.save(forget):
            return False
        self._elsewhere, self._unchecked = kept, unchecked
        for tab in self.tabs():
            tab.forget_repos(paths)
        noun = "repository" if len(paths) == 1 else "repositories"
        self._status(
            f"Removed {len(paths)} {noun} from the saved list. Their folders are untouched."
        )
        self._update_empty_state()
        return True

    def _integration(self, install, dialog, kinds=None):
        dialog.reject()
        chosen = normalize_kinds(kinds if kinds is not None else self.menu_kinds())

        def done(warnings):
            if install:
                message = "Explorer menu installed. Right-click a patch, a ZIP or a folder and choose Open with Patch2Repo."
                if warnings:
                    message += " " + " ".join(warnings)
                self._status(message, "warn" if warnings else "ok")
            else:
                self._status(
                    "Explorer menu removed. Saved repositories and recovery copies are kept.", "ok"
                )

        def work():
            if install:
                self.store.set("menu_kinds", list(chosen))
                result = install_menu(self.store.folder, chosen)
                prune_installations(self.store.folder, {result.target})
                return result.warnings
            uninstall_menu()
            return ()

        self._run("Updating Explorer integration…", work, done)

    def shortcut_steps(self):
        """(icon, title, detail, keys) for the steps every patch goes through."""
        confirm = (
            "Automatic after the last change."
            if self.option("confirm_when_reviewed")
            else "Ticks the box next to Apply."
        )
        apply = "Press again to commit, then push."
        if self.option("commit_after_apply"):
            apply = (
                "Commits and pushes too." if self.option("push_after_commit") else "Commits too."
            )
        return (
            (
                "chevron-down",
                "Next change",
                "Continues in the next file.",
                KEYS["next_change"],
            ),
            ("check-circle", "Confirm", confirm, KEYS["confirm"]),
            ("bolt", "Apply", apply, KEYS["apply"]),
        )

    def shortcut_columns(self):
        """Three columns of (title, rows); each row is (icon, action, keys)."""
        review = (
            ("chevron-up", "Previous change", KEYS["prev_change"]),
            ("chevrons-down", "Next file", KEYS["next_file"]),
            ("chevrons-up", "Previous file", KEYS["prev_file"]),
            ("check-circle", "Mark file reviewed", KEYS["mark"]),
            ("search", "Find in code", KEYS["find"]),
            ("filter", "Filter files", KEYS["goto_file"]),
            ("pilcrow", "Show spaces and tabs", KEYS["whitespace"]),
            ("markdown", "Raw Markdown text", KEYS["raw_text"]),
        )
        selected = (
            ("edit", "Edit the result", KEYS["edit_result"]),
            ("save", "Save the edit", KEYS["save_edit"]),
            ("code", "Open in editor", KEYS["editor"]),
            ("folder-search", "Show in Explorer", KEYS["reveal"]),
        )
        code = (
            ("declaration", "Show declaration", KEYS["declaration"]),
            ("references", "Find references", KEYS["references"]),
            ("arrow-left", "Back and forward in names", "Alt+← →"),
            ("comment-plus", "Comment on this line", KEYS["remark"]),
            ("comments", "Copy your comments", KEYS["copy_remarks"]),
            ("comment-off", "Remove new code comments", KEYS["cleanup"]),
            ("agent", "Copy a problem for Claude", KEYS["agent"]),
        )
        finish = (
            ("upload", "Apply, commit and push now", KEYS["through"]),
            ("undo", "Undo apply", KEYS["undo"]),
            ("commit", "Copy commit message", KEYS["copy_commit"]),
            ("layers", "Apply, commit or push all", KEYS["apply_all"]),
            ("power", "Close patch or window", KEYS["finish"]),
        )
        patches = (
            ("chevron-right", "Next patch", KEYS["next_tab"]),
            ("chevron-left", "Previous patch", KEYS["prev_tab"]),
            ("folder-open", "Open patches or a ZIP", KEYS["open"]),
            ("folder", "Open a folder", KEYS["open_folder"]),
            ("save", "Save a copy", KEYS["save_copy"]),
            ("x", "Close patch", KEYS["close_tab"]),
        )
        app = (
            ("scan", "Scan saved repositories", KEYS["scan"]),
            ("shield-check", "Check again", KEYS["check"]),
            ("history", "History", KEYS["history"]),
            ("sliders", "Settings", KEYS["settings"]),
            ("columns", "Switch view", "Ctrl+1…5"),
        )
        return (
            (("Review", review), ("Selected file", selected)),
            (("Code", code), ("Finish", finish)),
            (("Patches", patches), ("Repository and app", app)),
        )

    def help(self):
        from .dialogs import ShortcutsDialog

        dialog = ShortcutsDialog(self, self.shortcut_steps(), self.shortcut_columns())
        dialog.exec()
        dialog.deleteLater()

    def about(self):
        from .dialogs import AboutDialog

        dialog = AboutDialog(self)
        dialog.exec()
        dialog.deleteLater()

    # window events

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow():
            for tab in self.tabs():
                tab.tools.forget()
            self._look_outside(force=True)
            self._recheck_updates()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.overlay.setGeometry(self.centralWidget().rect())

    def _dropped(self, event) -> list[str]:
        urls = event.mimeData().urls()
        return [u.toLocalFile() for u in urls if u.isLocalFile()]

    def dragEnterEvent(self, event):
        if self._dropped(event):
            event.acceptProposedAction()
            self.overlay.setGeometry(self.centralWidget().rect())
            self.overlay.raise_()
            self.overlay.show()

    def dragLeaveEvent(self, event):
        self.overlay.hide()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        self.overlay.hide()
        paths = self._dropped(event)
        if paths:
            self.open_paths(paths)
            event.acceptProposedAction()

    def closeEvent(self, event):
        writing = self._job is not None and self._job_vital
        busy = next((tab for tab in self.tabs() if tab.must_finish() or tab.queued_write()), None)
        if writing or busy is not None:
            if busy is not None and not writing and self.current_tab() is not busy:
                self.select_tab(busy)
            if self.current_tab() is None:
                self.empty.status.note(STILL_WORKING, "warn")
            else:
                self._status(STILL_WORKING, "warn")
            event.ignore()
            return
        checking = next((tab for tab in self.tabs() if tab.checks_before_writing()), None)
        if checking is not None and not self._close_warned:
            self._close_warned = True
            self.select_tab(checking)
            self._status(
                "Not applied yet, still checking for updates. Close again to stop here.", "warn"
            )
            event.ignore()
            return
        if not self._closing_done:
            for tab in self.tabs():
                if not tab.can_close():
                    self.select_tab(tab)
                    event.ignore()
                    return
        self.save(
            lambda: self.store.set("geometry", bytes(self.saveGeometry().toBase64()).decode())
        )
        self.hide()
        self._watch.stop()
        self._loads.clear()
        self._batch = None
        jobs = [job for tab in self.tabs() for job, _, _ in tab.abandon()]
        others = (self._loader, self._job, *self._retired, *self._update_jobs.values())
        jobs += [job for job in others if job is not None]
        self._loader = self._job = None
        self._update_jobs.clear()
        for job in jobs:
            job.token.cancel()
        for job in jobs:
            job.wait()
        self.writer.finish()
        event.accept()
