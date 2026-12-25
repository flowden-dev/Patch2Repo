"""Settings, About and keyboard shortcut dialogs."""

from __future__ import annotations

import platform
import sys
from pathlib import Path

from PySide6 import __version__ as pyside_version
from PySide6.QtCore import QSignalBlocker, QSize, Qt, QUrl, qVersion
from PySide6.QtGui import QColor, QDesktopServices, QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFontComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QToolButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import __version__, icons
from .components import app_pixmap, file_tag, fit_chip, icon_label, linked_options, mono, rule
from .desktop import DETECTED, LABELS, PRESETS, resolve_editor
from .integration import KIND_LABELS, KINDS
from .storage import path_key
from .theme import MONO_FAMILY, C

REPOSITORY_URL = "https://github.com/flowden-dev/Patch2Repo"
COL_PATH, COL_UPDATES, COL_ONLY = range(3)
PAGES = ("General", "Commit", "Repositories", "System")
OPTION_GROUPS = (
    (
        "Before applying",
        "check-circle",
        (("confirm_when_reviewed", "Tick the review box for me when I have seen all changes"),),
    ),
    (
        "After applying",
        "commit",
        (
            ("commit_after_apply", "Commit right after applying the patch"),
            ("push_after_commit", "Push right after the commit"),
            ("close_after_apply", "Close the tab when the patch is committed and pushed"),
            ("copy_commit_on_apply", "Copy the commit message after applying the patch"),
        ),
    ),
)


def _heading(text: str, icon_name: str) -> QWidget:
    widget = QWidget()
    row = QHBoxLayout(widget)
    row.setContentsMargins(0, 6, 0, 0)
    row.setSpacing(8)
    row.addWidget(icon_label(icon_name, "signal", 16))
    label = QLabel(text)
    label.setObjectName("cardTitle")
    row.addWidget(label)
    row.addStretch()
    return widget


def _note(text: str = "", name: str = "faint") -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setWordWrap(True)
    return label


def _wordmark(size: float = 13) -> QLabel:
    label = QLabel(
        f'<span style="color:{C.TEXT}">patch</span>'
        f'<span style="color:{C.SIGNAL}">2</span>'
        f'<span style="color:{C.TEXT}">repo</span>'
    )
    label.setObjectName("wordmark")
    if size != 13:
        label.setStyleSheet(f"font-size: {size}pt;")
    return label


def _page() -> tuple[QWidget, QVBoxLayout]:
    page = QWidget()
    layout = QVBoxLayout(page)
    layout.setContentsMargins(18, 12, 18, 12)
    layout.setSpacing(10)
    return page, layout


class SettingsDialog(QDialog):
    def __init__(self, window, page: str = ""):
        super().__init__(window)
        self.window = window
        store = window.store
        self.setWindowTitle("Settings")
        self.setMinimumWidth(700)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 10, 8, 14)
        outer.setSpacing(10)
        self.pages = QTabWidget()
        self.pages.setDocumentMode(True)
        outer.addWidget(self.pages, 1)
        self._editor_paths = dict(store.get("editor_paths", {}) or {})

        general, layout = _page()
        layout.addWidget(_heading("Git", "branch"))
        git_row = QHBoxLayout()
        current = window.engine.git.executable if window.engine else ""
        self.git_path = QLineEdit(store.get("git", current) or current)
        self.git_path.setPlaceholderText(
            "Found automatically when empty"
            if window.engine
            else "Git was not found. Choose git.exe with Browse."
        )
        browse = QPushButton(icons.icon("folder"), " Browse…")
        browse.clicked.connect(self._choose_git)
        git_row.addWidget(self.git_path, 1)
        git_row.addWidget(browse)
        layout.addLayout(git_row)

        layout.addWidget(_heading("Review", "columns"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(8)
        self.code_font = QFontComboBox()
        self.code_font.setFontFilters(QFontComboBox.FontFilter.MonospacedFonts)
        self.code_font.setCurrentFont(QFont(store.get("code_font", MONO_FAMILY) or MONO_FAMILY))
        self.font_size = QSpinBox()
        self.font_size.setRange(8, 22)
        self.font_size.setValue(store.get("font_size", 11))
        self.font_size.setSuffix(" pt")
        grid.addWidget(QLabel("Code font"), 0, 0)
        grid.addWidget(self.code_font, 0, 1)
        grid.addWidget(self.font_size, 0, 2)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)

        layout.addWidget(_heading("Editor", "code"))
        rows = QGridLayout()
        rows.setHorizontalSpacing(10)
        rows.setVerticalSpacing(8)
        rows.setColumnStretch(1, 1)
        self.editor = QComboBox()
        for key, label in PRESETS:
            self.editor.addItem(label, key)
        self.editor.setCurrentIndex(max(0, self.editor.findData(store.get("editor", "auto"))))
        rows.addWidget(QLabel("Open files with"), 0, 0)
        rows.addWidget(self.editor, 0, 1)
        self.editor_command = QLineEdit(store.get("editor_command", ""))
        self.editor_command.setPlaceholderText('"C:\\Tools\\editor.exe" --line {line} "{file}"')
        self.editor_command.setObjectName("search")
        self.command_label = QLabel("Command")
        rows.addWidget(self.command_label, 1, 0)
        rows.addWidget(self.editor_command, 1, 1)
        self.editor_path = QLineEdit()
        self._found_editor = ""
        self.editor_browse = QPushButton(icons.icon("folder"), " Browse…")
        self.editor_browse.clicked.connect(self._choose_editor)
        self.program_label = QLabel("Program")
        rows.addWidget(self.program_label, 2, 0)
        program_row = QHBoxLayout()
        program_row.setSpacing(10)
        program_row.addWidget(self.editor_path, 1)
        program_row.addWidget(self.editor_browse)
        rows.addLayout(program_row, 2, 1)
        for part in (grid, rows):
            part.setColumnMinimumWidth(0, self.fontMetrics().horizontalAdvance("Open files with"))
        layout.addLayout(rows)
        self.editor_problem = _note(name="warnNote")
        layout.addWidget(self.editor_problem)
        self.editor.currentIndexChanged.connect(self._editor_selected)
        self.editor_command.textChanged.connect(self._check_editor)
        self.editor_path.textChanged.connect(self._editor_path_changed)
        self.editor_path.editingFinished.connect(self._show_program)
        layout.addStretch()
        self.pages.addTab(general, icons.icon("sliders"), "General")

        commit, layout = _page()
        self.options = {}
        for title, icon_name, switches in OPTION_GROUPS:
            layout.addWidget(_heading(title, icon_name))
            for key, text in switches:
                box = QCheckBox(text)
                box.setChecked(store.get(key, key == "copy_commit_on_apply") is True)
                layout.addWidget(box)
                self.options[key] = box
                box.toggled.connect(lambda on, key=key: self._link_options(key, on))
        layout.addStretch()
        self.pages.addTab(commit, icons.icon("commit"), "Commit")

        repositories, layout = _page()
        self.repo_heading = _heading("Saved repositories", "repo")
        layout.addWidget(self.repo_heading)
        self.repo_list = QTreeWidget()
        self.repo_list.setObjectName("repoChoices")
        self.repo_list.setMinimumHeight(220)
        self.repo_list.setIconSize(QSize(14, 14))
        self.repo_list.setRootIsDecorated(False)
        self.repo_list.setHeaderLabels(["Repository", "Check for updates", "Only apply"])
        titles = self.repo_list.headerItem()
        titles.setToolTip(COL_UPDATES, "Look for new commits on the server before applying")
        titles.setToolTip(COL_ONLY, "You commit and push in another program")
        header = self.repo_list.header()
        header.setStretchLastSection(False)
        header.setSectionsMovable(False)
        header.setSectionResizeMode(COL_PATH, QHeaderView.ResizeMode.Stretch)
        for column in (COL_UPDATES, COL_ONLY):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        self.repo_list.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.repo_list.setSelectionMode(QTreeWidget.SelectionMode.ExtendedSelection)
        layout.addWidget(self.repo_list, 1)
        repo_buttons = QHBoxLayout()
        self.remove_repo = QPushButton(icons.icon("trash"), " Remove")
        self.remove_repo.setToolTip("Take them off this list. The folders stay.")
        self.remove_repo.clicked.connect(self._remove_selected)
        self.remove_missing = QPushButton(icons.icon("x-circle"), " Remove missing folders")
        self.remove_missing.clicked.connect(self._remove_missing)
        repo_buttons.addWidget(self.remove_repo)
        repo_buttons.addWidget(self.remove_missing)
        repo_buttons.addStretch()
        layout.addLayout(repo_buttons)
        self._elsewhere = {path_key(path): path for path in window.elsewhere_repos()}
        self._unchecked = {path_key(path): path for path in window.unchecked_repos()}
        self.repo_list.itemSelectionChanged.connect(
            lambda: self.remove_repo.setEnabled(bool(self.repo_list.selectedItems()))
        )
        self._fill_repos()
        self.repo_list.itemChanged.connect(self._repo_ticked)
        self.pages.addTab(repositories, icons.icon("repo"), "Repositories")

        system, layout = _page()
        layout.addWidget(_heading('Show "Open with Patch2Repo" when you right-click', "plug"))
        state, detail = window.integration_state()
        self._menu_installed = state in ("installed", "broken")
        self._told = False
        self.menu_kinds = {}
        chosen = window.menu_kinds()
        for kind in KINDS:
            box = QCheckBox(KIND_LABELS[kind])
            box.setChecked(kind in chosen)
            box.setEnabled(sys.platform == "win32")
            box.clicked.connect(self._tell_when)
            layout.addWidget(box)
            self.menu_kinds[kind] = box
        if state == "broken":
            layout.addWidget(_note(detail, "warnNote"))
        integration = QHBoxLayout()
        self.install = QPushButton(
            icons.icon("plug", "signal"), " Repair" if self._menu_installed else " Install"
        )
        self.remove = QPushButton(icons.icon("unplug"), " Remove")
        self.install.clicked.connect(lambda: window._integration(True, self, self._chosen_kinds()))
        self.remove.clicked.connect(lambda: window._integration(False, self))
        self.install.setEnabled(sys.platform == "win32")
        self.remove.setEnabled(sys.platform == "win32" and self._menu_installed)
        for button in (self.install, self.remove):
            integration.addWidget(button)
        integration.addStretch()
        layout.addLayout(integration)
        layout.addWidget(_heading("Where Patch2Repo keeps its files", "folder"))
        data_row = QHBoxLayout()
        path = QLineEdit(str(window.store.folder))
        path.setReadOnly(True)
        path.setCursorPosition(0)
        data_row.addWidget(path, 1)
        data = QPushButton(icons.icon("folder"), " Open folder")
        data.clicked.connect(window.open_data_folder)
        data_row.addWidget(data)
        layout.addLayout(data_row)
        layout.addStretch()
        self.pages.addTab(system, icons.icon("plug"), "System")

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        bottom = QHBoxLayout()
        bottom.setContentsMargins(10, 0, 10, 0)
        bottom.addWidget(buttons)
        outer.addLayout(bottom)
        if page in PAGES:
            self.pages.setCurrentIndex(PAGES.index(page))
        self._editor_selected()

    def _link_options(self, key: str, on: bool):
        current = {name: box.isChecked() for name, box in self.options.items()}
        for name, state in linked_options(key, on, current).items():
            self.options[name].setChecked(state)

    def _choose_git(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Locate Git", "", "Git (git.exe git);;All files (*)"
        )
        if path:
            self.git_path.setText(path)

    def _choose_editor(self):
        key = self.editor.currentData()
        label = LABELS.get(key, "editor")
        path, _ = QFileDialog.getOpenFileName(
            self, f"Locate {label}", "", "Programs (*.exe);;All files (*)"
        )
        if path:
            self.editor_path.setText(str(Path(path)))

    def _editor_selected(self, *_):
        key = self.editor.currentData()
        custom = key == "custom"
        for widget in (self.command_label, self.editor_command):
            widget.setVisible(custom)
        for widget in (self.program_label, self.editor_path):
            widget.setVisible(not custom)
        self.editor_browse.setVisible(key in DETECTED)
        self.editor_path.setReadOnly(key not in DETECTED)
        self.editor_path.setPlaceholderText(
            "Not found. Choose the program with Browse."
            if key in DETECTED
            else "No editor was found on this computer."
        )
        found = None if custom else resolve_editor(key, "", self._other_paths(key))
        self._found_editor = found.executable if found else ""
        self._show_program()

    def _other_paths(self, key: str) -> dict:
        """Auto picks between all editors, so it knows the chosen files too."""
        return self._editor_paths if key not in DETECTED else {}

    def _show_program(self):
        """The program in use: the chosen file, otherwise the one that was found."""
        chosen = self._editor_paths.get(self.editor.currentData(), "")
        with QSignalBlocker(self.editor_path):
            self.editor_path.setText(chosen or self._found_editor)
            self.editor_path.setCursorPosition(0)
        self._check_editor()

    def _editor_path_changed(self, text):
        key = self.editor.currentData()
        if key in DETECTED:
            value = text.strip().strip('"')
            # a program that was found is looked up again next time, because it may move
            if value and value != self._found_editor:
                self._editor_paths[key] = value
            else:
                self._editor_paths.pop(key, None)
        self._check_editor()

    def _check_editor(self, *_):
        key = self.editor.currentData()
        problem = ""
        chosen = self._editor_paths.get(key, "")
        if key in DETECTED and chosen and not Path(chosen).is_file():
            problem = "This file does not exist."
        elif key == "custom":
            try:
                resolve_editor(key, self.editor_command.text())
            except ValueError as exc:
                problem = str(exc)
        self.editor_problem.setText(problem)
        self.editor_problem.setVisible(bool(problem))

    def _tell_when(self):
        """Once per visit: the switches wait for Save."""
        if self._menu_installed and not self._told:
            self._told = True
            QMessageBox.information(
                self, "Right-click menu", "The right-click menu changes after you click Save."
            )

    def _repo_ticked(self, item, column):
        path = item.data(COL_PATH, Qt.ItemDataRole.UserRole)
        ticked = item.checkState(column) == Qt.CheckState.Checked
        for owner, paths, listed in (
            (COL_ONLY, self._elsewhere, ticked),
            (COL_UPDATES, self._unchecked, not ticked),
        ):
            if column == owner:
                paths.pop(path_key(path), None)
                if listed:
                    paths[path_key(path)] = path

    def _fill_repos(self):
        blocker = QSignalBlocker(self.repo_list)
        self.repo_list.clear()
        repos = self.window.saved_repos()
        for path in repos:
            exists = Path(path).is_dir()
            item = QTreeWidgetItem([path, "", ""])
            item.setData(COL_PATH, Qt.ItemDataRole.UserRole, path)
            item.setSizeHint(COL_PATH, QSize(0, 28))
            for column, ticked in (
                (COL_UPDATES, path_key(path) not in self._unchecked),
                (COL_ONLY, path_key(path) in self._elsewhere),
            ):
                item.setCheckState(
                    column, Qt.CheckState.Checked if ticked else Qt.CheckState.Unchecked
                )
            item.setToolTip(COL_PATH, path if exists else f"{path}\nThis folder no longer exists.")
            if not exists:
                item.setIcon(COL_PATH, icons.icon("x-circle", "error"))
                item.setForeground(COL_PATH, Qt.GlobalColor.gray)
            self.repo_list.addTopLevelItem(item)
        blocker.unblock()
        heading = self.repo_heading.findChild(QLabel, "cardTitle")
        heading.setText(f"Saved repositories: {len(repos)}")
        self.remove_repo.setEnabled(False)
        self.remove_missing.setEnabled(any(not Path(p).is_dir() for p in repos))

    def _remove_repos(self, paths):
        if paths and self.window._forget_repos(paths):
            for path in paths:
                self._elsewhere.pop(path_key(path), None)
                self._unchecked.pop(path_key(path), None)
            self._fill_repos()

    def _remove_selected(self):
        chosen = self.repo_list.selectedItems()
        paths = [item.data(COL_PATH, Qt.ItemDataRole.UserRole) for item in chosen]
        self._remove_repos(paths)

    def _remove_missing(self):
        paths = [p for p in self.window.saved_repos() if not Path(p).is_dir()]
        self._remove_repos(paths)

    def _chosen_kinds(self) -> list[str]:
        return [kind for kind, box in self.menu_kinds.items() if box.isChecked()]

    def values(self) -> dict:
        paths = {
            key: value
            for key, value in self._editor_paths.items()
            if key in DETECTED and isinstance(value, str) and value
        }
        return {
            "git": self.git_path.text().strip(),
            "font_size": self.font_size.value(),
            "code_font": self.code_font.currentFont().family(),
            "editor": self.editor.currentData(),
            "editor_command": self.editor_command.text().strip(),
            "editor_paths": paths,
            "menu_kinds": self._chosen_kinds(),
            "commit_elsewhere": list(self._elsewhere.values()),
            "skip_update_check": list(self._unchecked.values()),
            **{key: box.isChecked() for key, box in self.options.items()},
        }


def _shown(names, limit: int = 3) -> str:
    text = ", ".join(names[:limit])
    return text + (f" and {len(names) - limit} more" if len(names) > limit else "")


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def describe_update(state) -> str:
    """One or two sentences about a repository that is not simply up to date."""
    if state.status == "failed":
        return f"{state.problem} So the repository may be out of date."
    if state.status == "diverged":
        own = "1 commit" if state.ahead == 1 else f"{state.ahead} commits"
        return (
            f"{state.branch} has {own} the server does not have, and {state.upstream} has "
            f"{state.missing} you don't have. Patch2Repo does not merge them. Pull in your Git "
            "program."
        )
    return f"{state.branch} is {state.missing} behind {state.upstream}."


class UpdateDialog(QDialog):
    """Asks what to do about repositories that are not up to date.

    `items` holds (state, outlook, files the update shares with the patch)."""

    def __init__(self, window, kind: str, items: list):
        super().__init__(window)
        self.choice = "cancel"
        self.setMinimumWidth(520)
        states = [state for state, _, _ in items]
        behind = [state for state in states if state.status == "behind"]
        failed = [state for state in states if state.status == "failed"]
        single = states[0] if len(states) == 1 else None
        if single is None:
            title = f"{len(states)} repositories need a look"
        elif single.status == "behind":
            title = f"{single.name} has an update"
        elif single.status == "diverged":
            title = f"{single.name} and its server differ"
        else:
            title = f"{single.name} could not be checked"
        self.setWindowTitle(title)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(10)
        heading = QLabel(title)
        heading.setObjectName("bigTitle")
        heading.setTextFormat(Qt.TextFormat.PlainText)
        heading.setWordWrap(True)
        layout.addWidget(heading)
        can_update = bool(behind)
        for state, outlook, shared in items:
            text = describe_update(state)
            layout.addWidget(self._text(text if single else f"{state.name}: {text}", "text"))
            if single and state.commits:
                layout.addWidget(self._commits(state))
            if state.status == "behind":
                layout.addWidget(self._text(self._effect(kind, outlook, shared, single), "dim"))
                if kind == "commit" and shared:
                    can_update = False
        held = [state for state in states if state.behind]
        if kind == "apply" and held and window and window.option("commit_after_apply"):
            skipped = "Apply only" if single else "Apply without updating"
            text = f"{skipped} changes the files and leaves the commit to you, because a push "
            layout.addWidget(self._text(text + "would be refused.", "dim"))
        self.stop = QCheckBox(f"Don't check {single.name} for updates again" if single else "")
        self.stop.setVisible(single is not None)
        layout.addSpacing(4)
        layout.addWidget(self.stop)
        row = QHBoxLayout()
        row.setSpacing(8)
        row.addStretch()
        again = any(shared for _, _, shared in items)
        verb = "commit" if kind == "commit" else "review again" if single and again else "apply"
        if failed and not behind:
            self._choice(row, "Try again", "retry", "refresh")
        skip = f"{kind.capitalize()} anyway" if failed and single else f"{kind.capitalize()} only"
        if single is None:
            skip = f"{kind.capitalize()} without updating"
        self._choice(row, skip, "skip", "commit" if kind == "commit" else "bolt")
        if can_update:
            main = self._choice(row, f"Update and {verb}", "update", "save")
            main.setObjectName("batch")
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        layout.addLayout(row)
        first = "update" if can_update else "retry" if failed and not behind else ""
        self._focus = next((b for b in self.buttons() if b.property("choice") == first), cancel)
        self._focus.setDefault(True)
        self._focus.setFocus()

    @staticmethod
    def _text(text: str, name: str) -> QLabel:
        label = _note(text, name)
        label.setTextFormat(Qt.TextFormat.PlainText)
        return label

    def _commits(self, state) -> QLabel:
        lines = [
            f"{c.short}  {_cut(c.subject, 38)}  ({_cut(c.author, 14)})" for c in state.commits[:6]
        ]
        if state.behind > len(lines):
            lines.append(f"and {state.behind - len(lines)} more")
        label = QLabel("\n".join(lines))
        label.setObjectName("commitText")
        label.setTextFormat(Qt.TextFormat.PlainText)
        return label

    @staticmethod
    def _effect(kind: str, outlook: str, shared: list, single) -> str:
        if not shared:
            return f"The update does not touch the files of {'this patch' if single else 'your patches'}."
        if kind == "commit":
            return (
                f"The update also changes {_shown(shared)}, which you have changed here. So it "
                "cannot be installed before this commit. Commit, then pull in your Git program."
            )
        if outlook == "applied":
            return "The update already contains this patch."
        if outlook == "conflict":
            return (
                f"The update also changes {_shown(shared)}, and the patch does not fit that "
                "version. After the update you need a new patch."
            )
        return f"The update also changes {_shown(shared)}, so you review the patch once more."

    def _choice(self, row, text: str, choice: str, icon_name: str) -> QPushButton:
        button = QPushButton(icons.icon(icon_name, "signal" if choice == "update" else "dim"), "")
        button.setText(f" {text}")
        button.setProperty("choice", choice)
        button.clicked.connect(lambda: self._choose(choice))
        row.addWidget(button)
        return button

    def buttons(self) -> list[QPushButton]:
        return [b for b in self.findChildren(QPushButton) if b.property("choice")]

    def _choose(self, choice: str):
        self.choice = choice
        self.accept()

    def stops_checking(self) -> bool:
        return self.stop.isVisibleTo(self) and self.stop.isChecked()


def _chip(icon_name: str, text: str) -> QToolButton:
    chip = QToolButton()
    chip.setObjectName("chip")
    chip.setCheckable(True)
    chip.setAutoExclusive(True)
    chip.setIcon(icons.icon(icon_name))
    chip.setIconSize(QSize(14, 14))
    chip.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    chip.setText(f" {text}")
    chip.setCursor(Qt.CursorShape.PointingHandCursor)
    return chip


class CleanupDialog(QDialog):
    """The comments a patch adds, all ticked, to take them out of one file or the whole patch.

    `found` holds the files with new comments, `current` the index of the file on screen."""

    def __init__(self, window, found: list, current: int):
        super().__init__(window)
        self.found, self._current = found, current
        self.setWindowTitle("Remove new comments")
        rows = sum(len(item.comments) + 1 for item in found)
        self.resize(760, max(260, min(560, 170 + 28 * rows)))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(icon_label("comment-off", "signal", 22))
        title = QLabel("New comments")
        title.setObjectName("bigTitle")
        head.addWidget(title)
        head.addSpacing(6)
        total = sum(len(item.comments) for item in found)
        here = next((item for item in found if item.index == current), None)
        self.file_chip = _chip("file", f"This file  {len(here.comments) if here else 0}")
        self.patch_chip = _chip("patch", f"Whole patch  {total}")
        self.file_chip.setEnabled(here is not None)
        for chip in (self.file_chip, self.patch_chip):
            fit_chip(chip)
            chip.setVisible(len(found) > 1 or here is None)
            chip.clicked.connect(self._scope)
            head.addWidget(chip)
        head.addStretch()
        self.all_button = QToolButton()
        self.all_button.setObjectName("ghost")
        self.all_button.setIcon(icons.icon("check"))
        self.all_button.setToolTip("Tick or untick everything")
        self.all_button.setAccessibleName("Tick or untick everything")
        self.all_button.clicked.connect(self._toggle_all)
        head.addWidget(self.all_button)
        layout.addLayout(head)
        self.tree = QTreeWidget()
        self.tree.setObjectName("repoChoices")
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(18)
        self.tree.setUniformRowHeights(True)
        self.tree.setTextElideMode(Qt.TextElideMode.ElideRight)
        for item in found:
            folder, _, name = item.path.rpartition("/")
            row = QTreeWidgetItem([f"{name}  ·  {folder}" if folder else name])
            row.setData(0, Qt.ItemDataRole.UserRole, item.index)
            row.setFont(0, mono(9, True))
            row.setToolTip(0, item.path)
            _, color = file_tag(item.path)
            row.setIcon(0, icons.icon("file-code", color))
            row.setFlags(row.flags() | Qt.ItemFlag.ItemIsAutoTristate)
            row.setSizeHint(0, QSize(0, 28))
            for comment in item.comments:
                text = " ".join(comment.text.split())
                child = QTreeWidgetItem([f"{comment.line:>5}   {text}"])
                child.setData(0, Qt.ItemDataRole.UserRole, comment)
                child.setFont(0, mono(9))
                child.setForeground(0, QColor(C.DIM))
                child.setToolTip(0, comment.text)
                child.setCheckState(0, Qt.CheckState.Checked)
                row.addChild(child)
            self.tree.addTopLevelItem(row)
        self.tree.expandAll()
        self.tree.itemChanged.connect(self._count)
        layout.addWidget(self.tree, 1)
        bottom = QHBoxLayout()
        bottom.addStretch()
        self.remove = QPushButton(icons.icon("comment-off", "signal"), "")
        self.remove.setObjectName("batch")
        self.remove.clicked.connect(self.accept)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        bottom.addWidget(self.remove)
        bottom.addWidget(cancel)
        layout.addLayout(bottom)
        (self.file_chip if here is not None else self.patch_chip).setChecked(True)
        self._scope()
        self.remove.setDefault(True)
        self.remove.setFocus()

    def _rows(self):
        return [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]

    def _scope(self):
        whole = self.patch_chip.isChecked()
        for row in self._rows():
            index = row.data(0, Qt.ItemDataRole.UserRole)
            row.setHidden(not whole and index != self._current)
        self._count()

    def chosen(self) -> dict[int, tuple]:
        """The ticked comments by file, in the visible files only."""
        result = {}
        for row in self._rows():
            if row.isHidden():
                continue
            ticked = tuple(
                row.child(i).data(0, Qt.ItemDataRole.UserRole)
                for i in range(row.childCount())
                if row.child(i).checkState(0) == Qt.CheckState.Checked
            )
            if ticked:
                result[row.data(0, Qt.ItemDataRole.UserRole)] = ticked
        return result

    def _count(self, *_):
        count = sum(len(comments) for comments in self.chosen().values())
        noun = "comment" if count == 1 else "comments"
        self.remove.setText(f" Remove {count} {noun}")
        self.remove.setEnabled(count > 0)

    def _toggle_all(self):
        rows = [row for row in self._rows() if not row.isHidden()]
        full = all(row.checkState(0) == Qt.CheckState.Checked for row in rows)
        state = Qt.CheckState.Unchecked if full else Qt.CheckState.Checked
        for row in rows:
            for i in range(row.childCount()):
                row.child(i).setCheckState(0, state)


class ProblemDialog(QDialog):
    """Asks what went wrong, to put it into a message for an agent."""

    def __init__(self, window, name: str, text: str = ""):
        super().__init__(window)
        self.setWindowTitle("Message for Claude")
        self.resize(720, 400)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(icon_label("agent", "signal", 22))
        title = QLabel("What went wrong?")
        title.setObjectName("bigTitle")
        head.addWidget(title)
        head.addStretch()
        target = QLabel(name)
        target.setObjectName("hoverPlace")
        target.setTextFormat(Qt.TextFormat.PlainText)
        head.addWidget(target)
        layout.addLayout(head)
        self.editor = QPlainTextEdit(text)
        self.editor.setObjectName("commitEditor")
        self.editor.setPlaceholderText(
            "Paste the build output or the error, or describe the problem.\n\n"
            "The code it names and the changes of the patch are added for you."
        )
        self.editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.editor.textChanged.connect(self._changed)
        layout.addWidget(self.editor, 1)
        bottom = QHBoxLayout()
        self.clear = QPushButton(icons.icon("x"), " Clear")
        self.clear.setObjectName("ghost")
        self.clear.clicked.connect(self.editor.clear)
        bottom.addWidget(self.clear)
        bottom.addStretch()
        self.copy = QPushButton(icons.icon("copy", "signal"), " Copy message")
        self.copy.setObjectName("batch")
        self.copy.setToolTip("Copy the message with the code · Ctrl+Enter")
        self.copy.clicked.connect(self.accept)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        bottom.addWidget(self.copy)
        bottom.addWidget(cancel)
        layout.addLayout(bottom)
        for keys in ("Ctrl+Return", "Ctrl+Enter"):
            QShortcut(QKeySequence(keys), self, self._accept)
        self._changed()
        (self.copy if text else self.editor).setFocus()

    def _changed(self):
        filled = bool(self.text())
        self.copy.setEnabled(filled)
        self.clear.setVisible(filled)

    def _accept(self):
        if self.copy.isEnabled():
            self.accept()

    def text(self) -> str:
        return self.editor.toPlainText().strip()


class AboutDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.setWindowTitle("About")
        self.setFixedWidth(460)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(10)
        top = QHBoxLayout()
        top.setSpacing(16)
        logo = QLabel()
        logo.setPixmap(app_pixmap(64, self.devicePixelRatioF()))
        top.addWidget(logo, 0, Qt.AlignmentFlag.AlignVCenter)
        head = QVBoxLayout()
        head.setSpacing(4)
        head.addStretch()
        head.addWidget(_wordmark(16))
        version = QLabel(f"Version {__version__}")
        version.setObjectName("dim")
        head.addWidget(version)
        head.addStretch()
        top.addLayout(head, 1)
        layout.addLayout(top)
        layout.addWidget(rule())
        facts = QGridLayout()
        facts.setHorizontalSpacing(14)
        facts.setVerticalSpacing(5)
        rows = (
            ("Git", window.git_version or "not found"),
            ("Qt", f"{qVersion()}  (PySide6 {pyside_version})"),
            ("Python", f"{platform.python_version()}  {platform.machine() or ''}".strip()),
            ("Data", str(window.store.folder)),
        )
        for i, (name, value) in enumerate(rows):
            key = QLabel(name)
            key.setObjectName("faint")
            text = QLabel(value)
            text.setObjectName("mono")
            text.setWordWrap(True)
            text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            facts.addWidget(key, i, 0, Qt.AlignmentFlag.AlignTop)
            facts.addWidget(text, i, 1)
        facts.setColumnStretch(1, 1)
        layout.addLayout(facts)
        layout.addWidget(rule())
        bottom = QHBoxLayout()
        credit = QLabel("Made by flowden. MIT license.")
        credit.setObjectName("faint")
        bottom.addWidget(credit, 1)
        source = QPushButton(icons.icon("external"), " GitHub")
        source.setToolTip(REPOSITORY_URL)
        source.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(REPOSITORY_URL)))
        bottom.addWidget(source)
        layout.addLayout(bottom)


def _keycaps(keys: str) -> QWidget:
    """One cap per key of a shortcut such as Ctrl+Shift+Tab."""
    holder = QWidget()
    row = QHBoxLayout(holder)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(3)
    for key in keys.split("+"):
        cap = QLabel({"Return": "Enter", "Down": "↓", "Up": "↑"}.get(key, key))
        cap.setObjectName("keycap")
        cap.setAlignment(Qt.AlignmentFlag.AlignCenter)
        cap.ensurePolished()
        cap.setFixedSize(max(24, cap.sizeHint().width()), 23)
        row.addWidget(cap)
    return holder


class ShortcutsDialog(QDialog):
    """The three steps of every patch on top, everything else in aligned rows below."""

    ROW_HEIGHT = 32
    CARD_WIDTH = 366

    def __init__(self, parent, steps, columns):
        super().__init__(parent)
        self.setWindowTitle("Keyboard shortcuts")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)
        flow = QHBoxLayout()
        flow.setSpacing(12)
        for number, (icon_name, title, detail, keys) in enumerate(steps, 1):
            flow.addWidget(self._step(number, icon_name, title, detail, keys), 1)
        layout.addLayout(flow)
        body = QHBoxLayout()
        body.setSpacing(12)
        cards = []
        for groups in columns:
            column = QVBoxLayout()
            column.setSpacing(12)
            for title, rows in groups:
                cards.append(self._group(title, rows))
                column.addWidget(cards[-1])
            column.addStretch()
            body.addLayout(column, 1)
        layout.addLayout(body)
        width = max(self.CARD_WIDTH, *(card.sizeHint().width() for card in cards))
        for card in cards:
            card.setFixedWidth(width)
        layout.setSizeConstraint(QVBoxLayout.SizeConstraint.SetFixedSize)

    @staticmethod
    def _step(number: int, icon_name: str, title: str, detail: str, keys: str) -> QFrame:
        card = QFrame()
        card.setObjectName("stepCard")
        column = QVBoxLayout(card)
        column.setContentsMargins(14, 12, 14, 12)
        column.setSpacing(6)
        head = QHBoxLayout()
        head.setSpacing(8)
        count = QLabel(str(number))
        count.setObjectName("stepNumber")
        head.addWidget(count)
        head.addWidget(icon_label(icon_name, "signal", 18))
        name = QLabel(title)
        name.setObjectName("stepTitle")
        head.addWidget(name)
        head.addStretch()
        head.addWidget(_keycaps(keys))
        column.addLayout(head)
        text = QLabel(detail)
        text.setObjectName("dim")
        column.addWidget(text)
        return card

    def _group(self, title: str, rows) -> QFrame:
        card = QFrame()
        card.setObjectName("card")
        column = QVBoxLayout(card)
        column.setContentsMargins(14, 10, 14, 6)
        column.setSpacing(0)
        heading = QLabel(title)
        heading.setObjectName("cardTitle")
        column.addWidget(heading)
        column.addSpacing(4)
        for i, (icon_name, text, keys) in enumerate(rows):
            if i:
                column.addWidget(rule())
            line = QWidget()
            line.setObjectName("shortcutRow")
            line.setFixedHeight(self.ROW_HEIGHT)
            row = QHBoxLayout(line)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(10)
            row.addWidget(icon_label(icon_name, "dim", 16))
            row.addWidget(QLabel(text))
            row.addStretch()
            row.addWidget(_keycaps(keys))
            column.addWidget(line)
        return card
