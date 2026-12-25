"""The code tools of one patch tab: declarations, usages and review comments."""

from __future__ import annotations

import logging
import re
from functools import partial
from pathlib import Path

from PySide6.QtCore import QObject, QPoint, QRect, QTimer, Signal
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox

from . import icons
from .diff import MAX_LINES, MAX_SYNTAX_BYTES, Line, character_index, display_text, highlighted
from .feedback import Remark, dump_remarks, load_remarks, moved, remarks_message
from .jobs import Job
from .lookup import Found, Place, Workspace, source_text
from .peek import HoverCard, PeekPopup, RemarkPopup, RemarksPopup
from .symbols import chain, family, outline

HOVER_DELAY = 350
_SPECIAL = re.compile("[\x00-\x08\x0b-\x1f\x7f-\xa0\xad\u200b-\u200f\u2028-\u202e\ufeff]")


class CodeTools(QObject):
    remarks_changed = Signal()

    def __init__(self, tab, view):
        super().__init__(tab)
        self.tab, self.view = tab, view
        self.remarks: list[Remark] = []
        self._workspace: Workspace | None = None
        self._review = None
        self._texts: dict[tuple[str, bool], tuple[Line, ...] | None] = {}
        self._jobs: dict[str, Job] = {}
        self._replaced: set[Job] = set()
        self.card: HoverCard | None = None
        self.popup: PeekPopup | None = None
        self._spot: tuple | None = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(HOVER_DELAY)
        self._timer.timeout.connect(self._hover)
        view.pointed.connect(self._pointed)
        view.asked.connect(self._asked)
        view.menu_wanted.connect(self._menu)
        view.remark_wanted.connect(self.write_remark)

    # background work

    def run(self, slot: str, work, done, failed=None):
        """Run a question off the UI thread. A newer one for the same slot replaces it."""
        self._drop(slot)
        job = Job(work, self.tab)
        self._jobs[slot] = job
        self.tab._render_jobs.add(job)

        def finished():
            replaced = job in self._replaced
            if job.abandoned and not replaced:
                return
            self._replaced.discard(job)
            self.tab._render_jobs.discard(job)
            job.deleteLater()
            if replaced:
                return
            if self._jobs.get(slot) is job:
                del self._jobs[slot]
            if job.error is not None:
                logging.getLogger("patch2repo").warning("Code tools: %s\n%s", job.error, job.trace)
                if failed:
                    failed(str(job.error).splitlines()[0])
            else:
                done(job.value)
            self.tab.host.job_finished(self.tab)

        job.finished.connect(finished)
        job.start()

    def _drop(self, slot: str):
        job = self._jobs.pop(slot, None)
        if job is not None:
            self._replaced.add(job)
            job.token.cancel()

    def stop(self):
        """End all questions, because files are about to be written."""
        running = list(self._jobs.values())
        for slot in list(self._jobs):
            self._drop(slot)
        for job in running:
            job.wait(400)
        self.hide_card()
        if self.popup is not None and self.popup.isVisible():
            self.popup.close()

    def forget(self):
        """Read the repository again, because other programs may have changed it."""
        if self.popup is not None and self.popup.isVisible():
            return
        self._workspace = None
        self._texts.clear()

    def writing(self) -> bool:
        """Another tab changes files of this repository right now."""
        return not self.tab.host.may_start(self.tab, "read", self.tab.target())

    def on_code(self) -> bool:
        """Whether the comparison is in front. Shortcuts from another page only go there."""
        if self.tab._editing is not None:
            return False
        if self.tab.tabs.currentIndex() != 0:
            self.tab.tabs.setCurrentIndex(0)
            return False
        return True

    def workspace(self) -> Workspace | None:
        review, engine = self.tab.review, self.tab.engine
        if review is None or engine is None:
            return None
        if self._workspace is None or self._review is not review:
            self._workspace, self._review = Workspace(engine.git, review), review
            self._texts.clear()
        return self._workspace

    def file(self) -> str:
        change = self.tab.current_change()
        return change.path if change else ""

    def _path(self, after: bool) -> str:
        change = self.tab.current_change()
        if change is None:
            return ""
        return (change.new if after else change.old) or change.path

    def reads_code(self) -> bool:
        return bool(self.tab.review and family(self.file()) and not self.view.shows_formatted)

    def refresh(self):
        """Fit the editors to the file on screen."""
        code = self.reads_code() and not self.view.rendered.limited
        for editor in self.view.editors():
            editor.has_names = code
        self.show_marks()

    # hover

    def _pointed(self, after: bool, row: int, column: int):
        editor = self.view.right if after else self.view.left
        word = editor.word(row, column) if row >= 0 and editor.has_names else None
        spot = (after, row, word) if word else None
        if spot == self._spot:
            return
        self._spot = spot
        self.hide_card()
        self._timer.stop()
        if spot and not QApplication.activePopupWidget() and self.tab.isActiveWindow():
            self._timer.start()

    def hide_card(self):
        self._drop("hover")
        if self.card is not None:
            self.card.hide()

    def _hover(self):
        spot, workspace = self._spot, self.workspace()
        if spot is None or workspace is None or self.tab.busy() or self.writing():
            return
        after, row, word = spot
        place = self._place(after, row, word[0])
        if place is None:
            return

        def done(found: Found):
            if self._spot != spot or not found.declarations or QApplication.activePopupWidget():
                return
            if self.card is None:
                self.card = HoverCard(self.tab)
            editor = self.view.right if after else self.view.left
            self.card.show_found(found, editor.word_area(row, word[0]))

        self.run("hover", lambda: workspace.describe(place), done)

    def _place(self, after: bool, row: int, column: int) -> Place | None:
        found = self.view.source_place(after, row, column)
        if found is None:
            return None
        side, line, index = found
        return Place(self._path(side), line, index, side)

    # declarations and usages

    def _asked(self, what: str, after: bool, row: int, column: int):
        self.look_up(what, after, row, column)

    def ask(self, what: str):
        """A shortcut or the palette: use the name under the mouse or at the cursor."""
        if not self.tab.review:
            self.tab._status("Check a repository first, then names can be looked up.", "warn")
            return
        if not self.on_code():
            return
        if self.view.shows_formatted:
            self.tab._status("Switch to Raw text to look up names.", "info")
            return
        if not self.reads_code():
            self.tab._status("Names can only be looked up in code files.", "info")
            return
        editor = self.view.focused_editor()
        other = self.view.left if editor is self.view.right else self.view.right
        if other.viewport().underMouse():
            editor = other
        row, column = editor.current_place()
        if not editor.word(row, column):
            self.tab._status("Click a name in the code first, or point at it.", "info")
            return
        self.look_up(what, editor is self.view.right, row, column)

    def look_up(self, what: str, after: bool, row: int, column: int):
        self.hide_card()
        place = self._place(after, row, column)
        if place is None or self.workspace() is None:
            return
        if self.tab.busy() or self.writing():
            self.tab._status("Wait until the running work is done.", "warn")
            return
        editor = self.view.right if after else self.view.left
        if self.popup is None:
            self.popup = PeekPopup(self.tab, self)
        popup = self.popup
        popup.untouched_chip.setChecked(False)
        popup.open_at(editor.word_area(row, column), what)
        self._find(place, popup.show_found, popup.show_problem)

    def _find(self, place: Place, done, failed):
        workspace = self.workspace()

        def answered(found: Found):
            if found.problem == "keyword":
                failed(f"{found.name} is part of the language.")
            elif found.problem:
                failed("There is no name here.")
            else:
                done(found)

        self.run("find", lambda: workspace.find(place), answered, failed)

    # what the popup needs

    def repository_name(self) -> str:
        return self.tab.review.repo.root.name if self.tab.review else "this repository"

    def search(self, path: str, after: bool, line: Line, column: int, done, failed):
        if self.workspace() is None or line.number is None:
            failed("The patch is being checked again.")
            return
        place = Place(path, line.number, character_index(line.text, column), after)
        self._find(place, done, failed)

    def load(self, path: str, after: bool, done):
        """The lines of any file for the popup, with colors."""
        key, workspace = (path, after), self.workspace()
        if key in self._texts or workspace is None:
            done(self._texts.get(key))
            return

        def work():
            text = source_text(workspace.content(path, after))
            if text is None or text.count("\n") > MAX_LINES:
                return None
            if _SPECIAL.search(text):
                text = display_text(text)
            added = workspace.added(path) if after else frozenset()
            rows = text.removesuffix("\n").split("\n")
            colors = highlighted(text, path) if len(text) <= MAX_SYNTAX_BYTES else [()] * len(rows)
            return tuple(
                Line(row[:2000], i, "added" if i in added else "equal", spans)
                for i, (row, spans) in enumerate(zip(rows, colors, strict=False), 1)
            )

        def loaded(lines):
            self._texts[key] = lines
            done(lines)

        self.run("lines", work, loaded, lambda _: done(None))

    def can_show(self, path: str, after: bool = True) -> bool:
        return self.tab.index_of(path, after) >= 0

    def show_place(self, path: str, line: int, after: bool, column: int = -1, name: str = ""):
        self.tab.show_line(path, line, after, column, len(name))

    def open_editor(self, path: str, line: int):
        root = self.tab.target()
        if root:
            self.tab.open_file(Path(root).joinpath(*path.split("/")), line)

    def closed(self):
        self._drop("find")
        self._drop("lines")
        self.view.focused_editor().setFocus()

    # menu

    def _menu(self, after: bool, row: int, column: int, point: QPoint):
        editor = self.view.right if after else self.view.left
        keys = self.tab.host.KEYS
        menu = QMenu(self.tab)
        named = bool(editor.has_names and column >= 0 and editor.word(row, column))
        for icon, text, what, key in (
            ("declaration", "Show declaration", "declaration", "declaration"),
            ("usages", "Find usages", "usages", "usages"),
        ):
            action = menu.addAction(icons.icon(icon, "signal"), f"{text}\t{keys[key]}")
            action.setEnabled(named)
            action.triggered.connect(partial(self.look_up, what, after, row, column))
        menu.addSeparator()
        real = 0 <= row < len(editor.lines) and editor.lines[row].number is not None
        exists = row in editor.remarks
        action = menu.addAction(
            icons.icon("comment" if exists else "comment-plus", "amber" if exists else "signal"),
            f"{'Edit the comment' if exists else 'Comment on this line'}\t{keys['remark']}",
        )
        action.setEnabled(real and editor.takes_remarks)
        action.triggered.connect(partial(self.write_remark, after, row))
        menu.addSeparator()
        action = menu.addAction(icons.icon("copy"), "Copy\tCtrl+C")
        action.setEnabled(editor.textCursor().hasSelection())
        action.triggered.connect(editor.copy)
        action = menu.addAction(icons.icon("code"), f"Open in editor\t{keys['editor']}")
        action.setEnabled(self.tab.editor_button.isEnabled())
        action.triggered.connect(self.tab._open_in_editor)
        menu.exec(point)
        menu.deleteLater()

    # review comments

    def remark_at(self, path: str, after: bool, line: int) -> int:
        return next(
            (
                i
                for i, r in enumerate(self.remarks)
                if r.path == path and r.after == after and r.line <= line <= r.last
            ),
            -1,
        )

    def ask_remark(self):
        """The shortcut: comment on the line of the cursor or on the selected lines."""
        if not self.tab.review or not self.on_code():
            return
        if self.view.shows_formatted:
            self.tab._status("Switch to Raw text to comment on a line.", "info")
            return
        editor = self.view.focused_editor()
        after = editor is self.view.right
        row = self.view.focus_row()
        if not (0 <= row < len(editor.lines) and editor.lines[row].number is not None):
            # a gap on this side has its line on the other one
            after = not after
        self.write_remark(after, row)

    def write_remark(self, after: bool, row: int):
        self.hide_card()
        editor = self.view.right if after else self.view.left
        if not (0 <= row < len(editor.lines)) or editor.lines[row].number is None:
            return
        if not editor.takes_remarks or not self.tab.review:
            return
        path, line = self._path(after), editor.lines[row].number
        index = self.remark_at(path, after, line)
        if index >= 0:
            remark = self.remarks[index]
        else:
            first, last = self._selected_rows(editor, row)
            shown = [item for item in editor.lines[first : last + 1] if item.number is not None]
            scopes = chain(self.view.rendered.outlines[1 if after else 0], shown[0].number)
            functions = [s.name for s in scopes if s.kind == "function"]
            remark = Remark(
                path,
                shown[0].number,
                shown[-1].number,
                "",
                after,
                "\n".join(item.text for item in shown),
                functions[-1] if functions else "",
            )
        popup = RemarkPopup(self.tab, f"{Path(path).name}, {remark.where}", remark.text)
        popup.saved.connect(partial(self._keep, remark))
        popup.deleted.connect(partial(self._remove, remark))
        self._remark_popup = popup
        popup.open_at(self._row_area(editor, row))

    @staticmethod
    def _selected_rows(editor, row: int) -> tuple[int, int]:
        cursor = editor.textCursor()
        if cursor.hasSelection():
            document = editor.document()
            first = document.findBlock(cursor.selectionStart()).blockNumber()
            end = document.findBlock(cursor.selectionEnd())
            last = end.blockNumber()
            if cursor.selectionEnd() == end.position() and last > first:
                last -= 1
            if first <= row <= last and last - first < 200:
                return first, last
        return row, row

    @staticmethod
    def _row_area(editor, row: int) -> QRect:
        area = editor.word_area(row, 0)
        left = editor.gutter.mapToGlobal(QPoint(4, 0)).x()
        return QRect(left, area.top(), 40, area.height())

    def _keep(self, remark: Remark, text: str):
        kept = Remark(
            remark.path, remark.line, remark.last, text, remark.after, remark.code, remark.scope
        )
        if remark in self.remarks:
            self.remarks[self.remarks.index(remark)] = kept
        else:
            self.remarks.append(kept)
            order = {c.path: i for i, c in enumerate(self.tab.patch.files)}
            self.remarks.sort(key=lambda r: (order.get(r.path, 0), r.line, not r.after))
        self._changed()

    def _remove(self, remark: Remark):
        if remark in self.remarks:
            self.remarks.remove(remark)
            self._changed()

    def _changed(self):
        self.show_marks()
        digest, rows = self.tab.patch.digest, dump_remarks(self.remarks)
        self.tab.host.save(lambda: self.tab.store.save_remarks(digest, rows))
        self.remarks_changed.emit()

    def show_marks(self):
        for after, editor in ((False, self.view.left), (True, self.view.right)):
            path = self._path(after)
            marks = {}
            for remark in self.remarks:
                if remark.path == path and remark.after == after:
                    for row, line in enumerate(editor.lines):
                        if line.number is not None and remark.line <= line.number <= remark.last:
                            marks[row] = remark.text
            editor.set_remarks(marks)

    def patch_loaded(self, patch, edited: bool):
        """Comments of a patch come back when it is opened again, and move along with edits."""
        if edited and self.remarks:
            digest, rows = patch.digest, dump_remarks(self.remarks)
            self.tab.host.save(lambda: self.tab.store.save_remarks(digest, rows))
        else:
            paths = {p for change in patch.files for p in change.paths}
            try:
                saved = load_remarks(self.tab.store.remarks(patch.digest))
            except Exception as exc:
                logging.getLogger("patch2repo").warning("Comments: %s", exc)
                self.tab.diagnostics.appendPlainText(f"Your comments could not be read: {exc}")
                saved = []
            self.remarks = [r for r in saved if r.path in paths]
        self.remarks_changed.emit()

    def follow_edit(self, review):
        """Find the commented lines again after the patch was edited."""
        texts = {s.path: source_text(s.content) for s in review.after}
        self.remarks = [
            moved(r, texts[r.path].split("\n")) if r.after and texts.get(r.path) else r
            for r in self.remarks
        ]
        self._changed()

    def show_remarks(self, button):
        if not self.remarks:
            self.ask_remark()
            return
        popup = RemarksPopup(self.tab, self.remarks)
        popup.picked.connect(self._go_to_remark)
        popup.deleted.connect(lambda i: self._remove(self.remarks[i]))
        popup.copy_requested.connect(self.copy_remarks)
        popup.clear_requested.connect(self._clear)
        self._list_popup = popup
        popup.open_at(QRect(button.mapToGlobal(QPoint(0, 0)), button.size()))

    def _go_to_remark(self, index: int):
        remark = self.remarks[index]
        self.tab.show_line(remark.path, remark.line, remark.after)

    def _clear(self):
        count = "the comment" if len(self.remarks) == 1 else f"all {len(self.remarks)} comments"
        answer = QMessageBox.question(
            self.tab,
            "Delete comments?",
            f"Delete {count} on {self.tab.title()}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.remarks.clear()
            self._changed()

    def copy_remarks(self):
        if not self.remarks:
            self.tab._status("There are no comments yet. Click beside a line number.", "info")
            return
        QApplication.clipboard().setText(remarks_message(self.remarks, self.tab.subject()))
        count = "1 comment" if len(self.remarks) == 1 else f"{len(self.remarks)} comments"
        self.tab._status(f"Copied {count} as one message. Paste it into your chat.", "ok")


def outlines(rendered, before: str, after: str) -> tuple[tuple, tuple]:
    """Classes and functions of both sides of a comparison, for the bars above the code."""
    if rendered.limited:
        return (), ()
    try:
        return _outlines(rendered, before, after)
    except Exception as exc:
        # the comparison itself matters more than the bar above it
        logging.getLogger("patch2repo").warning("Outline of %s: %s", after, exc)
        return (), ()


def _outlines(rendered, before: str, after: str) -> tuple[tuple, tuple]:
    sides = []
    for lines, path in ((rendered.left, before), (rendered.right, after)):
        text = "\n".join(line.text for line in lines if line.number is not None)
        sides.append(
            outline(text, path) if family(path) and len(text) <= 4 * MAX_SYNTAX_BYTES else ()
        )
    return sides[0], sides[1]
