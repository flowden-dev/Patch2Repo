"""The window stays usable while Git, the disk and comparisons work in the background."""

import sys
import threading
import time

import pytest
from conftest import run
from PySide6.QtCore import QObject, Qt, QTimer
from test_code_tools import hub, look_up, show  # noqa: F401
from test_code_tools import window as shown  # noqa: F401
from test_finish import remote  # noqa: F401
from test_tabs import all_ready, open_window, two  # noqa: F401
from test_ui import make_window, ready

from patch2repo import cancel, helpers
from patch2repo.app import SWITCH_SECONDS
from patch2repo.comparison import Comparison, compared, pack, unpack
from patch2repo.desktop import shorten_waits
from patch2repo.engine import FileState, together
from patch2repo.jobs import Writer
from patch2repo.review import TAB_SOURCE
from patch2repo.window import MainWindow

CODE = "".join(f"int value_{i} = {i}; // number {i}\n" for i in range(2500)).encode()
MARKDOWN = b"# Title\n\nSome text with a ![picture](a.png).\n"


@pytest.fixture
def pool():
    pool = helpers.Helpers(2)
    pool.start()
    deadline = time.monotonic() + 30
    while pool.ready < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert pool.ready == 2
    yield pool
    pool.stop()


def works():
    code = CODE.replace(b"number 7\n", b"number seven\n").replace(b"int value_9 = 9;", b"")
    pictures = {True: {"a.png": b"new"}, False: {"a.png": b"old"}}
    return (
        Comparison(FileState("a.cpp", CODE), FileState("a.cpp", code), "a.cpp"),
        Comparison(FileState("a.cpp", None), FileState("a.cpp", b"int a;\n"), "a.cpp"),
        Comparison(FileState("a.bin", b"\0\1"), FileState("a.bin", b"\0\2"), "a.bin"),
        Comparison(
            FileState("a.md", MARKDOWN),
            FileState("a.md", MARKDOWN + b"\nMore\n"),
            "a.md",
            "Auto",
            None,
            pictures,
        ),
    )


# helper processes


def test_a_helper_gives_the_same_comparison(pool):
    for work in works():
        assert unpack(pool.run("compare", work)) == compared(work) == unpack(pack(compared(work)))


def test_a_helper_that_ends_is_replaced(pool):
    for helper in list(pool._ready):
        helper.process.kill()
        helper.process.wait(10)
    for _ in range(2):
        with pytest.raises(helpers.HelperGone):
            pool.run("compare", works()[1])
    deadline = time.monotonic() + 30
    while pool.ready < 2 and time.monotonic() < deadline:
        time.sleep(0.01)
    assert unpack(pool.run("compare", works()[1])).right


def test_without_helpers_the_thread_does_the_work(monkeypatch):
    broken = helpers.Helpers(1)
    monkeypatch.setattr(helpers, "command", lambda: ["patch2repo-no-such-program"])
    broken.start()
    monkeypatch.setattr(helpers, "_shared", broken)
    assert not helpers.up()
    assert helpers.compare(works()[1]) == compared(works()[1])
    broken.stop()


def test_stopping_ends_a_waiting_question_and_the_processes(pool):
    processes = [helper.process for helper in pool._ready]
    taken = [pool._take(helpers.Turn()), pool._take(helpers.Turn())]
    assert None not in taken
    answers = []

    def ask():
        try:
            pool.run("compare", works()[0])
        except helpers.HelperGone as exc:
            answers.append(str(exc))

    waiting = threading.Thread(target=ask)
    waiting.start()
    pool.stop()
    waiting.join(10)
    assert answers
    assert all(process.poll() is not None for process in processes)


def test_work_ahead_of_time_leaves_a_helper_free(pool):
    early = pool._take(helpers.Turn(urgent=False))
    assert early is not None
    assert not pool._spare()
    assert pool._take(helpers.Turn()) is not None


def test_waits_are_whole_milliseconds():
    # Windows waits (interval in microseconds) / 1000 milliseconds, without the fraction
    assert int(SWITCH_SECONDS * 1e6) // 1000 >= 1
    assert shorten_waits() is (sys.platform == "win32")


# saving in the background


def test_the_writer_keeps_the_order_and_reports_problems(qtbot):
    parent = QObject()
    writer = Writer(parent)
    done, problems = [], []

    def slow():
        time.sleep(0.05)
        done.append(1)

    writer.add(slow, problems.append)
    writer.add(lambda: done.append(2), problems.append)
    writer.add(lambda: 1 / 0, problems.append)
    assert writer.busy
    writer.settle()
    assert done == [1, 2]
    qtbot.waitUntil(lambda: not writer.busy)
    assert [type(problem) for problem in problems] == [ZeroDivisionError]
    writer.finish()
    # after closing, a late change is still saved
    writer.add(lambda: done.append(3), problems.append)
    assert done == [1, 2, 3]


# several questions to Git at once


def test_questions_run_together_and_the_first_problem_counts():
    meeting = threading.Barrier(2, timeout=10)

    def answer(value):
        meeting.wait()
        return value

    assert together(lambda: answer(1), lambda: answer(2)) == [1, 2]

    def fail(error, delay):
        time.sleep(delay)
        raise error

    with pytest.raises(KeyError):
        together(lambda: fail(KeyError("a"), 0.05), lambda: fail(ValueError("b"), 0))


def test_a_cancelled_job_also_stops_the_questions_it_asked():
    token = cancel.Token()
    kept = cancel.current.set(token)
    try:
        token.cancel()
        with pytest.raises(cancel.Cancelled):
            together(cancel.check, lambda: None)
    finally:
        cancel.current.reset(kept)


# working in one patch while another one is busy


def held_push(window, monkeypatch):
    """Every push waits until the returned event is set."""
    release, real = threading.Event(), window.engine.push

    def push(root, *args):
        release.wait(20)
        return real(root, *args)

    monkeypatch.setattr(window.engine, "push", push)
    return release


def add_server(tmp_path, repo):
    server = tmp_path / f"{repo.name}-server.git"
    run(tmp_path, "init", "-q", "--bare", str(server))
    run(repo, "remote", "add", "origin", str(server))
    run(repo, "push", "-qu", "origin", "HEAD")


def test_another_repository_does_not_wait_for_a_push(qtbot, tmp_path, two, monkeypatch):  # noqa: F811
    for repo in (two.alpha, two.beta):
        add_server(tmp_path, repo)
    window = open_window(qtbot, two.store, two.archive)
    first, second = all_ready(qtbot, window, 2)
    for key in ("commit_after_apply", "push_after_commit"):
        window.set_option(key, True)
    release = held_push(window, monkeypatch)
    first.ack.setChecked(True)
    first.apply()
    qtbot.waitUntil(lambda: first._doing == "push" and first._job is not None, timeout=15000)
    window.select_tab(second)
    window.set_option("push_after_commit", False)
    second.ack.setChecked(True)
    second.apply()
    qtbot.waitUntil(lambda: second.stage == "committed", timeout=15000)
    assert first.stage == "committed"
    release.set()
    qtbot.waitUntil(lambda: first.stage == "pushed" and window.idle(), timeout=15000)


def test_the_code_can_be_read_during_a_push(qtbot, tmp_path, repo, shown, monkeypatch):  # noqa: F811
    window = shown
    add_server(tmp_path, repo)
    tab = show(qtbot, window, "hub.cpp")
    tab.commit_panel.editor.setPlainText("Change the hub")
    release = held_push(window, monkeypatch)
    tab.ack.setChecked(True)
    tab.go_through()
    qtbot.waitUntil(lambda: tab._doing == "push" and tab._job is not None, timeout=15000)
    assert tab.can_read()
    assert tab.next_change.isEnabled()
    assert tab.files.isEnabled()
    names = [change.path for change in tab.patch.files]
    tab._select_file(names.index("hub.hpp"))
    qtbot.waitUntil(lambda: tab._current == names.index("hub.hpp"), timeout=5000)
    qtbot.waitUntil(lambda: "class Hub" in tab.diff.right.toPlainText(), timeout=5000)
    popup = look_up(qtbot, tab, "declaration", "record")
    assert popup.isVisible()
    release.set()
    qtbot.waitUntil(lambda: tab.stage == "pushed" and window.idle(), timeout=15000)
    popup.close()


# only what is on screen


def test_the_patch_text_is_loaded_when_its_page_opens(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    assert not tab.source_view.toPlainText()
    tab.tabs.setCurrentIndex(TAB_SOURCE)
    assert tab.source_view.toPlainText().encode() == patch.data
    assert tab.edit_button.isEnabled()


def test_the_window_gets_a_turn_between_two_tabs(qtbot, two, monkeypatch):  # noqa: F811
    turns, seen, real = [], [], MainWindow._add_tab

    def add(self, source):
        seen.append(len(turns))
        QTimer.singleShot(0, lambda: turns.append(source.name))
        return real(self, source)

    monkeypatch.setattr(MainWindow, "_add_tab", add)
    window = open_window(qtbot, two.store, two.archive)
    all_ready(qtbot, window, 2)
    assert seen == [0, 1]
    assert window.current_tab() is window.tabs()[0]


def test_only_visible_lines_get_their_colors(qtbot):
    from patch2repo.widgets import CompareEditor

    editor = CompareEditor()
    qtbot.addWidget(editor)
    editor.resize(600, 300)
    editor.show()
    editor.set_lines(compared(works()[0]).right)
    editor.grab()
    assert 0 < sum(editor._colored) < 100
    editor.goto(2000)
    editor.grab()
    assert editor._colored[2000]
    assert sum(editor._colored) < 200


def test_the_saved_font_is_used_from_the_start(qtbot, tmp_path, repo, patch):
    from patch2repo.storage import Store

    Store(tmp_path / "prefs").set("font_size", 15)
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    qtbot.wait(20)
    for editor in (tab.diff.left, tab.diff.right, tab.result_editor):
        assert editor.font().pointSizeF() == 15
    tab.tools.look_up("declaration", True, 0, 5)
    qtbot.waitUntil(lambda: not tab.tools._jobs, timeout=10000)
    assert tab.tools.popup.code.font().pointSizeF() == 15
    qtbot.keyClick(tab.tools.popup.code, Qt.Key.Key_Escape)
