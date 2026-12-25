"""Settings, About and keyboard shortcut dialogs."""

from __future__ import annotations

import platform
import sys
from pathlib import Path

from PySide6 import __version__ as pyside_version
from PySide6.QtCore import QSignalBlocker, QSize, Qt, QUrl, qVersion
from PySide6.QtGui import QDesktopServices, QFont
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
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from . import __version__, icons
from .components import app_pixmap, icon_label, linked_options, rule
from .desktop import DETECTED, LABELS, PRESETS, resolve_editor
from .integration import KIND_LABELS, KINDS
from .storage import path_key
from .theme import MONO_FAMILY, C

REPOSITORY_URL = "https://github.com/flowden-dev/Patch2Repo"
COL_PATH, COL_UPDATES, COL_ONLY = range(3)
PAGES = ("General", "Commit", "Repositories", "System")
OPTION_GROUPS = (
    (
        "Before apply",
        "check-circle",
        (
            (
                "confirm_when_reviewed",
                "Confirm when all files are reviewed",
                "Ticks the review box once every change was on screen. Apply still needs your click.",
            ),
        ),
    ),
    (
        "After apply",
        "commit",
        (
            (
                "commit_after_apply",
                "Commit after apply",
                "Uses the message from the Commit tab and includes only the patch's files.",
            ),
            (
                "push_after_commit",
                "Push after commit",
                "Runs a plain git push to the branch's upstream. Never forces. Needs the switch above.",
            ),
            (
                "close_after_apply",
                "Close when done",
                "Closes a patch once it is committed and pushed. Errors and required to-dos "
                "keep it open.",
            ),
            (
                "copy_commit_on_apply",
                "Copy the commit message after apply",
                "For committing in another Git client.",
            ),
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
        self.git_path.setPlaceholderText("Found automatically when empty")
        browse = QPushButton(icons.icon("folder"), " Browse…")
        browse.clicked.connect(self._choose_git)
        git_row.addWidget(self.git_path, 1)
        git_row.addWidget(browse)
        layout.addLayout(git_row)
        layout.addWidget(_note(window.git_version or "Git was not found."))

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
        editor_row = QHBoxLayout()
        self.editor = QComboBox()
        for key, label in PRESETS:
            self.editor.addItem(label, key)
        self.editor.setCurrentIndex(max(0, self.editor.findData(store.get("editor", "auto"))))
        editor_row.addWidget(QLabel("Open files with"))
        editor_row.addWidget(self.editor, 1)
        layout.addLayout(editor_row)
        self.editor_command = QLineEdit(store.get("editor_command", ""))
        self.editor_command.setPlaceholderText('"C:\\Tools\\editor.exe" --line {line} "{file}"')
        self.editor_command.setObjectName("search")
        layout.addWidget(self.editor_command)
        program_row = QHBoxLayout()
        self.editor_path = QLineEdit()
        self.editor_path.setPlaceholderText("Found automatically when empty")
        self.editor_browse = QPushButton(icons.icon("folder"), " Browse…")
        self.editor_browse.clicked.connect(self._choose_editor)
        self.program_label = QLabel("Program")
        program_row.addWidget(self.program_label)
        program_row.addWidget(self.editor_path, 1)
        program_row.addWidget(self.editor_browse)
        layout.addLayout(program_row)
        self.editor_note = _note()
        layout.addWidget(self.editor_note)
        self.editor.currentIndexChanged.connect(self._editor_selected)
        self.editor_command.textChanged.connect(self._editor_changed)
        self.editor_path.textChanged.connect(self._editor_path_changed)
        layout.addStretch()
        self.pages.addTab(general, icons.icon("sliders"), "General")

        commit, layout = _page()
        self.options = {}
        for title, icon_name, switches in OPTION_GROUPS:
            layout.addWidget(_heading(title, icon_name))
            for key, text, detail in switches:
                box = QCheckBox(text)
                box.setChecked(store.get(key, key == "copy_commit_on_apply") is True)
                layout.addWidget(box)
                hint = _note(detail)
                hint.setContentsMargins(24, 0, 0, 4)
                layout.addWidget(hint)
                self.options[key] = box
                box.toggled.connect(lambda on, key=key: self._link_options(key, on))
        layout.addStretch()
        self.pages.addTab(commit, icons.icon("commit"), "Commit")

        repositories, layout = _page()
        self.repo_heading = _heading("Saved repositories", "repo")
        layout.addWidget(self.repo_heading)
        layout.addWidget(
            _note(
                "Check for updates asks the server for new commits before a patch is applied. "
                "Only apply is for repositories you commit and push in another program, such as "
                "Visual Studio.",
                "dim",
            )
        )
        self.repo_list = QTreeWidget()
        self.repo_list.setObjectName("repoChoices")
        self.repo_list.setMinimumHeight(220)
        self.repo_list.setIconSize(QSize(14, 14))
        self.repo_list.setRootIsDecorated(False)
        self.repo_list.setHeaderLabels(["Repository", "Check for updates", "Only apply"])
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
        self.forget = QPushButton(icons.icon("trash"), " Forget selected")
        self.forget.clicked.connect(self._forget_selected)
        self.forget_missing = QPushButton(icons.icon("x-circle"), " Forget missing folders")
        self.forget_missing.clicked.connect(self._forget_missing)
        repo_buttons.addWidget(self.forget)
        repo_buttons.addWidget(self.forget_missing)
        repo_buttons.addStretch()
        layout.addLayout(repo_buttons)
        self._elsewhere = {path_key(path): path for path in window.elsewhere_repos()}
        self._unchecked = {path_key(path): path for path in window.unchecked_repos()}
        self._fill_repos()
        self.repo_list.itemChanged.connect(self._repo_ticked)
        self.pages.addTab(repositories, icons.icon("repo"), "Repositories")

        system, layout = _page()
        layout.addWidget(_heading("Explorer context menu", "plug"))
        state, detail = window.integration_state()
        layout.addWidget(_note("Show Open with Patch2Repo when you right-click:", "dim"))
        self.menu_kinds = {}
        chosen = window.menu_kinds()
        for kind in KINDS:
            box = QCheckBox(KIND_LABELS[kind])
            box.setChecked(kind in chosen)
            box.setEnabled(sys.platform == "win32")
            layout.addWidget(box)
            self.menu_kinds[kind] = box
        self.integration_note = _note(detail, "dim")
        layout.addWidget(self.integration_note)
        integration = QHBoxLayout()
        self.install = QPushButton(icons.icon("plug", "signal"), " Install / repair")
        self.remove = QPushButton(icons.icon("unplug"), " Remove menu")
        self.install.clicked.connect(lambda: window._integration(True, self, self._chosen_kinds()))
        self.remove.clicked.connect(lambda: window._integration(False, self))
        for button in (self.install, self.remove):
            button.setEnabled(sys.platform == "win32")
            integration.addWidget(button)
        integration.addStretch()
        layout.addLayout(integration)
        if state in ("installed", "broken"):
            layout.addWidget(_note("Changes to these switches take effect when you save."))
        layout.addWidget(_heading("Data", "folder"))
        layout.addWidget(
            _note(
                "Settings, saved repositories, recovery copies and the application log live here.",
                "dim",
            )
        )
        data_row = QHBoxLayout()
        path = QLabel(str(window.store.folder))
        path.setObjectName("mono")
        path.setWordWrap(True)
        path.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        data_row.addWidget(path, 1)
        data = QPushButton(icons.icon("folder"), " Open data folder")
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
        detected = key in DETECTED
        self.editor_command.setVisible(key == "custom")
        for widget in (self.program_label, self.editor_path, self.editor_browse):
            widget.setVisible(detected)
        self.editor_path.blockSignals(True)
        self.editor_path.setText(self._editor_paths.get(key, "") if detected else "")
        self.editor_path.blockSignals(False)
        self._editor_changed()

    def _editor_path_changed(self, text):
        key = self.editor.currentData()
        if key in DETECTED:
            value = text.strip().strip('"')
            if value:
                self._editor_paths[key] = value
            else:
                self._editor_paths.pop(key, None)
        self._editor_changed()

    def _editor_changed(self, *_):
        key = self.editor.currentData()
        chosen = self._editor_paths.get(key, "")
        if key in DETECTED and chosen and not Path(chosen).is_file():
            self.editor_note.setText(f"This file does not exist: {chosen}")
            return
        try:
            editor = resolve_editor(key, self.editor_command.text(), self._editor_paths)
        except ValueError as exc:
            self.editor_note.setText(str(exc))
            return
        if editor:
            self.editor_note.setText(f"Uses {editor.label}: {editor.executable}")
        elif key == "custom":
            self.editor_note.setText(
                "Enter a command. {file} and {line} are replaced when opening."
            )
        elif key in DETECTED:
            self.editor_note.setText(
                f"{LABELS[key]} was not found on this computer. Choose its program file with Browse."
            )
        else:
            self.editor_note.setText("Not found on this computer.")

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
        heading.setText(f"Saved repositories  ({len(repos)})")
        self.forget.setEnabled(bool(repos))
        self.forget_missing.setEnabled(any(not Path(p).is_dir() for p in repos))

    def _forget(self, paths):
        if paths and self.window._forget_repos(paths):
            for path in paths:
                self._elsewhere.pop(path_key(path), None)
                self._unchecked.pop(path_key(path), None)
            self._fill_repos()

    def _forget_selected(self):
        chosen = self.repo_list.selectedItems()
        paths = [item.data(COL_PATH, Qt.ItemDataRole.UserRole) for item in chosen]
        self._forget(paths)

    def _forget_missing(self):
        paths = [p for p in self.window.saved_repos() if not Path(p).is_dir()]
        self._forget(paths)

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
    CARD_WIDTH = 385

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
