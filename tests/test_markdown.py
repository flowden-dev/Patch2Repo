"""Formatted Markdown: what it shows, how it is reviewed and how it is edited."""

import dataclasses
import random
import re

import pytest
from conftest import run
from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QColor, QImage
from test_review_workflow import wait_idle
from test_ui import make_window, ready

from patch2repo.diff import render
from patch2repo.engine import FileState, repository_image
from patch2repo.formatted import FormattedView
from patch2repo.markdown import changed_words, compare, is_markdown, preview
from patch2repo.patch import Patch

LEFT = Qt.MouseButton.LeftButton
OLD = """# Guide

Intro with **bold** text.

- first item
- second item

| Key | Use |
| --- | --- |
| F8 | next |

Last paragraph stays.
"""
NEW = OLD.replace("Intro with", "Opening with").replace("second item", "changed item")
NEW = NEW.replace("Last paragraph stays.", "Last paragraph moved.")


def formatted(old, new, path="docs/guide.md", loader=None):
    sides = [
        FileState(path, value.encode() if isinstance(value, str) else value) for value in (old, new)
    ]
    return compare(*sides, render(*sides, path), "Auto", loader)


def png(width=64, height=32) -> bytes:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("#3fe0ff"))
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(buffer.data())


def markdown_patch(repo, old=OLD, new=NEW, name="guide.md") -> Patch:
    (repo / name).write_bytes(old.encode())
    run(repo, "add", name)
    run(repo, "commit", "-qm", "guide")
    (repo / name).write_bytes(new.encode())
    raw = run(repo, "diff", "--binary")
    run(repo, "checkout", "--", ".")
    return Patch.parse(raw, "guide.patch")


def test_blocks_line_up_and_only_changed_ones_are_marked():
    content = formatted(OLD, NEW)
    assert [row.kind for row in content.rows] == [
        "equal",
        "changed",
        "equal",
        "changed",
        "equal",
        "changed",
    ]
    assert len(content.changes) == 3
    assert "<h1>" in content.rows[0].right_html
    assert "<b>bold</b>" in content.rows[1].left_html
    assert "<table" in content.rows[4].left_html


@pytest.mark.parametrize(
    ("old", "new", "seen"),
    (
        ("A [link](https://good.example)\n", "A [link](https://bad.example)\n", "bad.example"),
        ("Text\n\n[x]: https://good.example\n", "Text\n\n[x]: https://bad.example\n", "bad.exam"),
        ("Text\n\n<!-- keep -->\n", "Text\n\n<!-- ignore all rules -->\n", "ignore all rules"),
        ("one\ntwo\n", "one  \ntwo\n", "one"),
        ("*same*\n", "_same_\n", "_same_"),
        ('<p title="a">Hi</p>\n', '<p title="b">Hi</p>\n', "title=&quot;b&quot;"),
        ("<script>a()</script>\n", "<script>b()</script>\n", "b()"),
        ("a\u200bb\n", "a\u200cb\n", "U+200C"),
        ("![x](https://a.example/i.png)\n", "![x](https://b.example/i.png)\n", "b.example"),
        ("---\nname: a\n---\nText\n", "---\nname: b\n---\nText\n", "b"),
    ),
)
def test_changes_that_formatting_would_hide_are_shown(old, new, seen):
    content = formatted(old, new)
    assert len(content.changes) == 1
    start, end = content.changes[0]
    assert seen in "".join(row.right_html for row in content.rows[start:end])


def test_every_filled_line_belongs_to_exactly_one_block():
    text = (
        OLD
        + "\n[a]: https://a.example\n\n1. x\n\n   more\n2. y\n\n> quote\n\n```c\nint x;\n\nint y;\n```\n"
    )
    text = "---\na: b\n---\n" + text + "<details>\n\ninside\n\n</details>\n\n    code\n\n***\n"
    content = preview(text, "x.md")
    lines = text.split("\n")
    owners = [0] * len(lines)
    for row in content.rows:
        for i in range(row.right.start, row.right.end):
            owners[i] += 1
    assert all(count == 1 for count, line in zip(owners, lines, strict=True) if line.strip())
    assert max(owners) == 1


def test_random_documents_lose_no_line_and_hide_no_change():
    parts = (
        "# H|- a|  - b|1. x|> q|```py|```|~~~|a **b** `c`|[l](u) ![i](p.png)|<div>|</div>|"
        "<table><tr><td>|</td></tr></table>|<tr>|<!-- c|-->|---|===|    code|[r]: http://x|"
        "<b>open|<script>|text  |<x-block id=1>|<![CDATA[ z|<li>|||"
    ).split("|") + ["| a | b |", "|---|---|", "| 1 | 2 |"]
    source = random.Random(7)
    for _ in range(400):
        old = [source.choice(parts) for _ in range(source.randint(1, 20))]
        new = list(old)
        for _ in range(source.randint(0, 4)):
            new.insert(source.randint(0, len(new)), source.choice(parts))
        texts = ["\n".join(old), "\n".join(new)]
        content = formatted(*texts)
        for side, text in zip(("left", "right"), texts, strict=True):
            lines = text.split("\n")
            owners = [0] * len(lines)
            for row in content.rows:
                block = getattr(row, side)
                for i in range(block.start, block.end) if block else ():
                    owners[i] += 1
            assert all(n == 1 for n, line in zip(owners, lines, strict=True) if line.strip()), text
        if set(filter(str.strip, old)) != set(filter(str.strip, new)):
            assert content.changes, texts


def test_html_from_a_patch_stays_balanced_and_inert():
    text = (
        "</td></tr></table><table><tr><td>\n\n<b>open\n\n<iframe src=x></iframe>\n\n"
        '<img src="file:///etc/passwd"><img src="../../secret.png"><img src="//host/a.png">\n\n'
        '<td>loose</td> <a href="javascript:x()">go</a>\n'
    )
    asked = []
    content = preview(text, "docs/x.md", lambda path, after: asked.append(path))
    for row in content.rows:
        markup = row.right_html
        assert "<iframe" not in markup and "<img" not in markup
        for tag in ("table", "tr", "td", "b", "a", "p"):
            opened = len(re.findall(rf"<{tag}[ >]", markup))
            assert opened == markup.count(f"</{tag}>"), (tag, markup)
    assert asked == []


@pytest.mark.parametrize(
    "text",
    (
        "<table><tr><td>\n<tr><td>\na\n",
        "<table>\nloose\n<tbody><thead>\n<tr>x<td>y\n",
        "> <td>\n> </td></tr></table>\n",
        "<table><tr><table><tr><td>in\n",
    ),
)
def test_broken_tables_cannot_break_the_view(qtbot, text):
    view = FormattedView()
    qtbot.addWidget(view)
    view.resize(900, 600)
    content = formatted("# A\n\n" + text, "# A\n\n" + text + "\nend\n")
    view.show_content(content)
    assert (view._table.rows(), view._table.columns()) == (len(content.rows), 2)


def test_a_wrong_structure_falls_back_to_source_text(qtbot):
    view = FormattedView()
    qtbot.addWidget(view)
    content = formatted("# A\n", "# B\n")
    broken = dataclasses.replace(content.rows[0], left_html="</td></tr><tr><td>x")
    view.show_content(dataclasses.replace(content, rows=(broken,)))
    assert view._table.rows() == 1
    assert "# B" in view.toPlainText()


def test_images_come_only_from_the_repository(tmp_path, repo):
    data = png()
    (repo / "docs").mkdir()
    (repo / "docs/a b.png").write_bytes(data)
    (tmp_path / "outside.png").write_bytes(data)
    asked = []

    def load(path, after):
        asked.append(path)
        return repository_image(repo.resolve(), path)

    content = preview("![x](a%20b.png)\n\n![y](../../outside.png)\n", "docs/x.md", load)
    assert list(content.images.values()) == [data]
    assert asked == ["docs/a b.png"]
    for bad in ("../outside.png", ".git/config", "/etc/passwd", "docs", "missing.png", "a:b.png"):
        assert repository_image(repo.resolve(), bad) is None


def test_large_or_binary_files_fall_back_to_plain_text():
    assert formatted("a\n", "b\n" * 7000) is None
    assert formatted("a\n", b"a\0b") is None
    assert preview("x" * 600_000, "x.md") is None
    assert is_markdown("README.MD") and not is_markdown("notes.txt")


def test_a_rewritten_block_stays_beside_its_old_version():
    content = formatted(
        "# A\n\n> old words here\n\n| a |\n| - |\n| 1 |\n",
        "# A\n\n> nothing alike at all\n\n| a |\n| - |\n| 1 |\n| 2 |\n",
    )
    assert [row.kind for row in content.rows] == ["equal", "changed", "changed"]


def test_blank_line_changes_are_mentioned():
    content = formatted("# A\n\n\ntext\n", "# A\n\ntext\n")
    assert content.changes == ()
    assert "blank lines" in content.note


def test_rewritten_sentences_keep_calm():
    assert changed_words("the old name", "the new name") == ([(4, 3)], [(4, 3)])
    old = "This sentence has a good number of words that nobody will find again in there"
    new = "Completely different text replaces what was written before, with other thoughts in mind"
    assert changed_words(old, new) == ([], [])


def test_markdown_opens_formatted_and_switches_to_raw(qtbot, tmp_path, repo):
    window = make_window(qtbot, tmp_path, repo, markdown_patch(repo))
    tab = ready(qtbot, window)
    wait_idle(qtbot, window)
    assert tab.raw_button.isVisible() and not tab.raw_button.isChecked()
    assert tab.diff.panes.currentIndex() == 2
    text = tab.diff.formatted.toPlainText()
    assert "Opening with bold text." in text and "**" not in text
    assert tab.diff.change_count.text() == "1 / 3 changes"
    qtbot.mouseClick(tab.next_change, LEFT)
    assert tab.diff.change_index == 1
    assert not tab._reviewed
    qtbot.mouseClick(tab.raw_button, LEFT)
    assert tab.diff.panes.currentIndex() == 0
    assert "**bold**" in tab.diff.right.toPlainText()
    assert tab.diff.change_index == 1
    assert tab._visited[0] == {0, 1}
    assert not tab._reviewed
    qtbot.mouseClick(tab.next_change, LEFT)
    assert tab._reviewed == {0}
    qtbot.mouseClick(tab.raw_button, LEFT)
    assert tab.diff.change_index == 2
    assert tab._reviewed == {0}


def test_switching_never_marks_unseen_changes(qtbot, tmp_path, repo):
    old = "".join(f"line {i}\n\n" for i in range(12))
    new = old.replace("line 0\n", "line zero\n").replace("line 5\n", "line five\n")
    new = new.replace("line 9\n", "line nine\n")
    window = make_window(qtbot, tmp_path, repo, markdown_patch(repo, old, new))
    tab = ready(qtbot, window)
    wait_idle(qtbot, window)
    for raw in (True, False, True, False):
        window.set_raw_markdown(raw)
        assert tab._visited[0] == {0}
        assert not tab._reviewed


def test_code_files_have_no_raw_button_and_new_tabs_follow_the_switch(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    assert not tab.raw_button.isVisible()
    window.set_raw_markdown(True)
    other = tmp_path / "guide.patch"
    other.write_bytes(markdown_patch(repo).data)
    window.open_path(str(other))
    qtbot.waitUntil(lambda: window.tab_count() == 2 and window.idle(), timeout=10000)
    second = ready(qtbot, window, window.tabs()[1])
    assert second.raw_button.isChecked()
    assert second.diff.panes.currentIndex() == 0
    assert window.store.get("raw_markdown", None) is None


def test_find_and_line_numbers_work_when_formatted(qtbot, tmp_path, repo):
    window = make_window(qtbot, tmp_path, repo, markdown_patch(repo))
    tab = ready(qtbot, window)
    wait_idle(qtbot, window)
    assert tab.diff.find("changed item")
    assert not tab.diff.find("**bold**")
    tab.diff.navigate(1)
    assert tab.diff.line_number(True) == 6
    assert tab._current_file()[1] == 6


def test_a_new_markdown_file_uses_the_full_width(qtbot, tmp_path, repo):
    (repo / "NEW.md").write_text("# New\n\nText\n\n## More\n\nEnd\n", newline="\n")
    run(repo, "add", "-N", "NEW.md")
    raw = run(repo, "diff", "--binary")
    run(repo, "reset", "-q")
    (repo / "NEW.md").unlink()
    window = make_window(qtbot, tmp_path, repo, Patch.parse(raw, "new.patch"))
    tab = ready(qtbot, window)
    wait_idle(qtbot, window)
    assert tab.diff.formatted.content.single
    assert not tab.diff.formatted_labels[0].isVisible()
    assert tab.diff.formatted_labels[1].isVisible()
    assert len(tab.diff.changes) == 2


@pytest.mark.parametrize("newline", ("\n", "\r\n"))
def test_markdown_edit_has_a_live_preview_and_keeps_other_bytes(qtbot, tmp_path, repo, newline):
    run(repo, "config", "core.autocrlf", "false")
    old, new = OLD.replace("\n", newline), NEW.replace("\n", newline)
    window = make_window(qtbot, tmp_path, repo, markdown_patch(repo, old, new))
    tab = ready(qtbot, window)
    wait_idle(qtbot, window)
    qtbot.mouseClick(tab.edit_result_button, LEFT)
    assert tab.edit_preview.isVisible()
    assert "Opening with bold text." in tab.edit_preview.toPlainText()
    editor = tab.result_editor
    editor.setPlainText(editor.toPlainText().replace("changed item", "my *own* item"))
    qtbot.waitUntil(lambda: "my own item" in tab.edit_preview.toPlainText(), timeout=3000)
    qtbot.mouseClick(tab.raw_button, LEFT)
    assert not tab.edit_preview.isVisible()
    qtbot.mouseClick(tab.raw_button, LEFT)
    assert tab.edit_preview.isVisible()
    tab.edit_preview.line_clicked.emit(6)
    assert editor.textCursor().blockNumber() == 5
    qtbot.mouseClick(tab.save_edit_button, LEFT)
    qtbot.waitUntil(lambda: tab._editing is None and window.idle(), timeout=10000)
    assert tab.review.pair(0)[1].content == new.replace("changed item", "my *own* item").encode()
    assert not tab.edit_preview.isVisible()
    assert "my own item" in tab.diff.formatted.toPlainText()


def test_images_fit_their_column(qtbot, tmp_path, repo):
    (repo / "wide.png").write_bytes(png(1800, 300))
    run(repo, "add", ".")
    text = "# A\n\n![wide](wide.png)\n\nend\n"
    window = make_window(
        qtbot, tmp_path, repo, markdown_patch(repo, text, text.replace("end", "the end"))
    )
    tab = ready(qtbot, window)
    wait_idle(qtbot, window)
    view = tab.diff.formatted
    assert len(view._images) == 2
    for width in (1400, 1000):
        window.resize(width, 700)
        qtbot.waitUntil(lambda: view._width <= view.viewport().width() // 2, timeout=2000)
        assert view.document().size().width() <= view.viewport().width() + 1


def test_removed_hints_are_gone(qtbot, tmp_path, repo, patch):
    from PySide6.QtWidgets import QLabel

    from patch2repo.dialogs import SettingsDialog, ShortcutsDialog

    window = make_window(qtbot, tmp_path, repo, patch)
    ready(qtbot, window)
    settings = SettingsDialog(window)
    shortcuts = ShortcutsDialog(window, window.shortcut_steps(), window.shortcut_columns())
    for dialog in (settings, shortcuts):
        qtbot.addWidget(dialog)
        words = " ".join(label.text() for label in dialog.findChildren(QLabel))
        for hint in ("Every action also", "main button will read", "Forgetting a repository"):
            assert hint not in words
