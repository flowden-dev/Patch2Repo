"""The status bar at the bottom, and what the window shows while work is running."""

import threading
import time

import pytest
from conftest import run
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QCloseEvent, QIcon
from PySide6.QtWidgets import QApplication
from test_mouse_flow import report
from test_ui import make_window, ready

from patch2repo import icons
from patch2repo import window as module
from patch2repo.components import EmptyState, StatusBanner
from patch2repo.engine import CommitError, Engine
from patch2repo.storage import Store

LEFT = Qt.MouseButton.LeftButton


@pytest.fixture
def slow_push(monkeypatch):
    """A push that starts for real but waits until the test lets it finish."""
    gate = threading.Event()
    push = Engine.push

    def waiting(self, root, *branch):
        assert gate.wait(20)
        return push(self, root, *branch)

    monkeypatch.setattr(Engine, "push", waiting)
    yield gate
    gate.set()


def connected(tmp_path, repo):
    remote = tmp_path / "remote.git"
    run(tmp_path, "init", "-q", "--bare", str(remote))
    run(repo, "remote", "add", "origin", str(remote))
    run(repo, "push", "-qu", "origin", "HEAD")


def open_patch(qtbot, tmp_path, repo, patch, *options, todo=()):
    connected(tmp_path, repo)
    report(tmp_path, todo=todo)
    window = make_window(qtbot, tmp_path, repo, patch)
    window.resize(1440, 860)
    for key in options:
        window.set_option(key, True)
    tab = ready(qtbot, window)
    qtbot.waitUntil(window.idle, timeout=10000)
    if not tab.ack.isChecked():
        qtbot.mouseClick(tab.ack, LEFT)
    return window, tab


def start_push(qtbot, tab):
    qtbot.mouseClick(tab.apply_button, LEFT)
    qtbot.waitUntil(lambda: tab._doing == "push" and tab._job is not None, timeout=15000)


def button(tab):
    return tab.apply_button.text().strip()


def test_status_bar_is_the_lowest_part_of_the_window(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    QApplication.processEvents()
    bottom = tab.status.mapTo(window, QPoint(0, tab.status.height())).y()
    assert bottom == window.height()
    assert tab.status.width() == window.width()
    assert tab.status.y() >= tab.dock.y() + tab.dock.height()


def test_a_running_push_never_looks_finished(qtbot, tmp_path, repo, patch, slow_push):
    window, tab = open_patch(
        qtbot, tmp_path, repo, patch, "commit_after_apply", "push_after_commit"
    )
    assert tab.status.tone == "info"
    start_push(qtbot, tab)
    assert button(tab) == "Pushing…"
    assert tab.apply_button.property("state") == "working"
    assert not tab.apply_button.isEnabled()
    assert tab.status.working
    assert tab.status_label.text().startswith("Pushing ")
    assert tab.steps() == (("Apply", "done"), ("Commit", "done"), ("Push", "active"))
    assert tab.status.track.isVisible()
    frame = tab.status._frame
    before = tab.status.grab().toImage()
    qtbot.waitUntil(lambda: tab.status._frame > frame + 5, timeout=3000)
    assert tab.status.grab().toImage() != before
    slow_push.set()
    qtbot.waitUntil(lambda: tab.stage == "pushed" and window.idle(), timeout=15000)
    assert button(tab) == "Pushed"
    assert tab.apply_button.property("state") == "done"
    assert not tab.status.working
    assert not tab.status._timer.isActive()
    assert "you can close the window" in tab.status_label.text()
    assert {state for _, state in tab.steps()} == {"done"}


def test_closing_during_a_push_waits_and_keeps_the_animation(
    qtbot, tmp_path, repo, patch, slow_push
):
    window, tab = open_patch(
        qtbot, tmp_path, repo, patch, "commit_after_apply", "push_after_commit"
    )
    start_push(qtbot, tab)
    running = tab.status_label.text()
    tab.status.NOTE_TIME = 150
    event = QCloseEvent()
    window.closeEvent(event)
    assert not event.isAccepted()
    assert "Still writing" in tab.status_label.text()
    assert tab.status.working
    assert not window.close_tab(tab)
    qtbot.waitUntil(lambda: tab.status_label.text() == running, timeout=3000)
    tab._status("Copied a path")
    slow_push.set()
    qtbot.waitUntil(lambda: tab.stage == "pushed" and window.idle(), timeout=15000)
    assert tab.status_label.text().startswith("Pushed ")
    qtbot.wait(250)
    assert tab.status_label.text().startswith("Pushed ")


def test_separate_clicks_name_the_next_step(qtbot, tmp_path, repo, patch):
    window, tab = open_patch(qtbot, tmp_path, repo, patch)
    assert tab.steps() == ()
    assert not tab.status.track.isVisible()
    qtbot.mouseClick(tab.apply_button, LEFT)
    qtbot.waitUntil(lambda: tab.stage == "applied" and window.idle(), timeout=15000)
    assert tab.steps() == (("Apply", "done"), ("Commit", "open"), ("Push", "open"))
    qtbot.mouseClick(tab.apply_button, LEFT)
    qtbot.waitUntil(lambda: tab.stage == "committed" and window.idle(), timeout=15000)
    assert button(tab) == "Push"
    assert "Click Push" in tab.status_label.text()
    assert tab.steps()[2] == ("Push", "open")
    qtbot.mouseClick(tab.apply_button, LEFT)
    qtbot.waitUntil(lambda: tab.stage == "pushed" and window.idle(), timeout=15000)


def test_a_failed_push_stops_the_animation_and_can_be_repeated(
    qtbot, tmp_path, repo, patch, monkeypatch
):
    window, tab = open_patch(
        qtbot, tmp_path, repo, patch, "commit_after_apply", "push_after_commit"
    )
    push = Engine.push

    def broken(self, root):
        raise CommitError("The push failed. Your commit is safe locally.")

    monkeypatch.setattr(Engine, "push", broken)
    qtbot.mouseClick(tab.apply_button, LEFT)
    qtbot.waitUntil(lambda: tab._push_failed and window.idle(), timeout=15000)
    assert tab.steps()[2] == ("Push", "failed")
    assert tab.status.tone == "error"
    assert not tab.status.working
    assert button(tab) == "Push" and tab.apply_button.isEnabled()
    monkeypatch.setattr(Engine, "push", push)
    qtbot.mouseClick(tab.apply_button, LEFT)
    qtbot.waitUntil(lambda: tab.stage == "pushed" and window.idle(), timeout=15000)
    assert tab.steps()[2] == ("Push", "done")


def test_the_finish_message_respects_open_work(qtbot, tmp_path, repo, patch):
    window, tab = open_patch(
        qtbot,
        tmp_path,
        repo,
        patch,
        "commit_after_apply",
        "push_after_commit",
        todo=["Run the database script."],
    )
    qtbot.mouseClick(tab.apply_button, LEFT)
    qtbot.waitUntil(lambda: tab.stage == "pushed" and window.idle(), timeout=15000)
    assert "To do: Run the database script." in tab.status_label.text()
    assert "you can close the window" not in tab.status_label.text()


def test_push_is_not_listed_without_an_upstream(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    qtbot.waitUntil(window.idle, timeout=10000)
    qtbot.mouseClick(tab.ack, LEFT)
    qtbot.mouseClick(tab.apply_button, LEFT)
    qtbot.waitUntil(lambda: tab.stage == "applied" and window.idle(), timeout=15000)
    assert [name for name, _ in tab.steps()] == ["Apply", "Commit"]


def test_no_job_leaves_the_animation_running(qtbot, tmp_path, repo, patch):
    window = make_window(qtbot, tmp_path, repo, patch)
    tab = ready(qtbot, window)
    for action in (tab.check, tab.detect, tab.revalidate):
        action()
        qtbot.waitUntil(window.idle, timeout=10000)
        assert not tab.status.working
        assert not tab.status._timer.isActive()
    assert not window.empty.status.working


def test_opening_from_the_start_page_is_animated(qtbot, tmp_path, repo, monkeypatch):
    gate = threading.Event()
    expand = module.expand
    monkeypatch.setattr(module, "expand", lambda path: gate.wait(20) and expand(path))
    window = module.MainWindow(Store(tmp_path / "store"))
    qtbot.addWidget(window)
    window.show()
    qtbot.waitUntil(window.idle, timeout=10000)
    window.open_path(str(tmp_path / "missing.patch"))
    status = window.empty.status
    assert status.isVisible() and status.working and status.loading
    assert "missing.patch" in status.label.text()
    gate.set()
    qtbot.waitUntil(window.idle, timeout=10000)
    assert not status.working and not status.loading
    assert status.tone == "error"


def test_elapsed_time_appears_after_two_seconds(qtbot, monkeypatch):
    banner = StatusBanner()
    qtbot.addWidget(banner)
    banner.set("Pushing…", "busy")
    now = [1500]
    monkeypatch.setattr(banner, "_clock", type("Clock", (), {"elapsed": lambda self: now[0]})())
    seen = []
    for now[0] in (1500, 3200, 75_000):
        banner._tick()
        seen.append(banner.elapsed.text())
    assert seen == ["", "3 s", "1:15"]
    banner.set("Pushed", "ok")
    assert banner.elapsed.text() == ""


def test_spinner_turns_and_stays_colored_on_a_disabled_button(qapp):
    frames = icons.spinner("signal", 16, 2.0)
    assert len({bytes(f.toImage().constBits()) for f in frames}) == icons.SPINNER_FRAMES
    icon = icons.spinner_icon(3)
    enabled = icon.pixmap(16, 16, QIcon.Mode.Normal).toImage()
    assert icon.pixmap(16, 16, QIcon.Mode.Disabled).toImage() == enabled


def test_start_page_status_is_at_the_bottom(qtbot):
    page = EmptyState()
    qtbot.addWidget(page)
    page.resize(1000, 640)
    page.show()
    page.show_status("Ready.")
    QApplication.processEvents()
    assert page.status.geometry().bottom() == page.rect().bottom()
    assert page.status.width() == page.width()


def test_ticks_are_cheap(qtbot):
    banner = StatusBanner()
    qtbot.addWidget(banner)
    banner.resize(1900, 32)
    banner.show()
    start = time.perf_counter()
    for _ in range(100):
        banner._tick()
        banner.repaint()
    assert (time.perf_counter() - start) / 100 < 0.02
