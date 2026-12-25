from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sys
import tempfile
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from PySide6.QtCore import QEvent, QLockFile, QObject, Qt, QTimer
from PySide6.QtGui import QFont, QGuiApplication
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox

from . import __version__, helpers
from .integration import KINDS, install_menu, normalize_kinds, prune_installations, uninstall_menu
from .storage import Store, data_override, legacy_directory
from .theme import C, load_fonts, stylesheet

HANDOFF_SECONDS = 6
MAX_PATHS = 64
# Windows cuts this to whole milliseconds, and with 0 the waiting threads would never rest
SWITCH_SECONDS = 0.001


class Instance:
    def __init__(self, store: Store):
        token = hashlib.sha256(str(store.folder.resolve()).encode()).hexdigest()[:24]
        self.name = "patch2repo-" + token
        self.lock = QLockFile(str(store.folder / "instance.lock"))
        self.lock.setStaleLockTime(0)
        self.server = QLocalServer()
        self.sockets = {}

    def _connect(self) -> QLocalSocket | None:
        # the first instance may still be starting when several patches open at once
        deadline = time.monotonic() + HANDOFF_SECONDS
        while True:
            socket = QLocalSocket()
            socket.connectToServer(self.name)
            if socket.waitForConnected(1000):
                return socket
            if time.monotonic() >= deadline or self.lock.tryLock(0):
                return None
            time.sleep(0.15)

    def acquire(self, paths: str | list[str] | None) -> bool:
        if isinstance(paths, str):
            paths = [paths]
        if not self.lock.tryLock(0):
            socket = self._connect()
            if socket is None:
                if self.lock.isLocked():
                    return self._listen()
                raise OSError(
                    "Patch2Repo is already running but is not responding. Wait for startup and try again."
                )
            payload = json.dumps({"paths": list(paths or [])}, ensure_ascii=True).encode() + b"\n"
            socket.write(payload)
            socket.flush()
            response = bytearray()
            deadline = time.monotonic() + 3
            while b"\n" not in response and time.monotonic() < deadline:
                if not socket.bytesAvailable():
                    socket.waitForReadyRead(max(1, int((deadline - time.monotonic()) * 1000)))
                response.extend(bytes(socket.readAll()))
                if len(response) > 16:
                    break
            if response == b"FULL\n":
                raise OSError("The open window already has 30 patches open. Close some first.")
            if response != b"OK\n":
                raise OSError("The open window did not accept the patch. Try again in that window.")
            socket.disconnectFromServer()
            return False
        return self._listen()

    def _listen(self) -> bool:
        QLocalServer.removeServer(self.name)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        if not self.server.listen(self.name):
            self.lock.unlock()
            raise OSError(self.server.errorString())
        return True

    def attach(self, window):
        def connected():
            while self.server.hasPendingConnections():
                socket = self.server.nextPendingConnection()
                self.sockets[socket] = bytearray()

                def read(s=socket):
                    buffer = self.sockets.get(s)
                    if buffer is None:
                        return
                    buffer.extend(bytes(s.readAll()))
                    if len(buffer) > 65536:
                        s.abort()
                        return
                    if b"\n" not in buffer:
                        return
                    try:
                        payload = json.loads(bytes(buffer))
                        paths = payload.get("paths")
                        if not isinstance(paths, list) or len(paths) > MAX_PATHS:
                            raise ValueError("invalid paths")
                        for path in paths:
                            if not isinstance(path, str) or not Path(path).is_absolute():
                                raise ValueError("invalid path")
                        if paths and not window.can_accept():
                            s.write(b"FULL\n")
                        else:
                            window.open_paths(paths)
                            window.bring_to_front()
                            s.write(b"OK\n")
                        s.flush()
                    except (ValueError, TypeError, AttributeError):
                        s.abort()
                    finally:
                        self.sockets.pop(s, None)

                def disconnected(s=socket):
                    self.sockets.pop(s, None)
                    s.deleteLater()

                socket.readyRead.connect(read)
                socket.disconnected.connect(disconnected)
                QTimer.singleShot(5000, socket, socket.disconnectFromServer)
                if socket.bytesAvailable():
                    read()

        self.server.newConnection.connect(connected)


class TitleBars(QObject):
    """Give every top-level window a dark caption on Windows."""

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Show and watched.isWidgetType() and watched.isWindow():
            from .desktop import style_title_bar

            style_title_bar(watched, C.PANEL, C.LINE_STRONG, C.TEXT)
        return False


def configure(app: QApplication) -> None:
    app.setApplicationName("Patch2Repo")
    app.setApplicationVersion(__version__)
    app.setStyle("Fusion")
    ui, mono = load_fonts()
    font = QFont(ui)
    font.setPointSizeF(9.5)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    app.setFont(font)
    app.setStyleSheet(stylesheet(mono))
    hints = QGuiApplication.styleHints()
    if hasattr(hints, "setColorScheme"):
        hints.setColorScheme(Qt.ColorScheme.Dark)
    if sys.platform == "win32":
        app._title_bars = TitleBars(app)
        app.installEventFilter(app._title_bars)


def _prune_later(store: Store) -> None:
    folders = [store.folder]
    if data_override() is None and legacy_directory() != store.folder:
        folders.append(legacy_directory())

    def work():
        for folder in folders:
            try:
                prune_installations(folder)
            except OSError as exc:
                logging.getLogger("patch2repo").warning("Old copies were not removed: %s", exc)

    threading.Thread(target=work, name="prune-copies", daemon=True).start()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="patch2repo", description="Review, apply and commit Git patches"
    )
    parser.add_argument(
        "paths",
        nargs="*",
        metavar="path",
        help="Patch, ZIP bundle or folder to open (never applied automatically)",
    )
    parser.add_argument("--version", action="version", version=__version__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--install-menu", action="store_true")
    mode.add_argument("--uninstall-menu", action="store_true")
    mode.add_argument(
        "--smoke-test", action="store_true", help="Open an isolated test window and exit"
    )
    args = parser.parse_args(argv)
    from .desktop import set_app_id, shorten_waits

    set_app_id()
    shorten_waits()
    app = QApplication.instance() or QApplication(sys.argv[:1])
    configure(app)
    test_dir = tempfile.TemporaryDirectory(prefix="patch2repo-smoke-") if args.smoke_test else None
    handler = None
    instance = None
    previous_hook = sys.excepthook
    try:
        store = Store(Path(test_dir.name) if test_dir else None)
        if args.install_menu:
            kinds = normalize_kinds(store.get("menu_kinds", list(KINDS))) or KINDS
            result = install_menu(store.folder, kinds)
            for warning in result.warnings:
                print(warning, file=sys.stderr)
            return 0
        if args.uninstall_menu:
            uninstall_menu()
            return 0
        if not test_dir:
            store.import_legacy()
        handler = RotatingFileHandler(
            store.folder / "application.log", maxBytes=1024 * 1024, backupCount=2, encoding="utf-8"
        )
        logging.getLogger("patch2repo").addHandler(handler)
        logging.getLogger("patch2repo").setLevel(logging.WARNING)
        initial = [str(Path(p).resolve()) for p in args.paths[:MAX_PATHS]]
        if test_dir:
            from .smoke import fixture

            repo, patch = fixture(Path(test_dir.name))
            store.remember(repo)
            initial = [str(patch)]
        instance = None if test_dir else Instance(store)
        if instance and not instance.acquire(initial):
            return 0
        from .window import MainWindow

        helpers.start()
        # threads hand over sooner, so the window does not wait for work in the background
        sys.setswitchinterval(SWITCH_SECONDS)
        window = MainWindow(store, initial)
        if instance:
            instance.attach(window)
            _prune_later(store)

        def report_exception(kind, value, trace):
            logging.getLogger("patch2repo").error("Unhandled error", exc_info=(kind, value, trace))
            QMessageBox.critical(
                window,
                "Unexpected error",
                f"{value}\n\nDetails were saved in application.log. If Apply was active, inspect working files and recovery copies before retrying.",
            )

        sys.excepthook = report_exception
        window.showMaximized()
        if test_dir:
            timer = QTimer(window)

            def finish_smoke():
                tab = window.current_tab()
                shown = tab and tab.review and tab.diff.rendered.left
                if window.idle() and shown and helpers.up():
                    window.close()

            QTimer.singleShot(15000, lambda: app.exit(1))

            timer.timeout.connect(finish_smoke)
            timer.start(100)
        return app.exec()
    except Exception as exc:
        if args.smoke_test:
            print(str(exc), file=sys.stderr)
        else:
            QMessageBox.critical(None, "Patch2Repo could not start", str(exc))
        return 1
    finally:
        sys.excepthook = previous_hook
        helpers.stop()
        if instance:
            instance.server.close()
            if instance.lock.isLocked():
                instance.lock.unlock()
        if handler:
            logging.getLogger("patch2repo").removeHandler(handler)
            handler.close()
        if test_dir:
            test_dir.cleanup()


if __name__ == "__main__":
    raise SystemExit(main())
