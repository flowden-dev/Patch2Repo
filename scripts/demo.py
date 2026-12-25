"""Render the documentation screenshots of the real UI against disposable sample repositories.

Usage: python scripts/demo.py [output-folder]   (default: docs/images)
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path

# popups need a screen that is larger than the default one. The path has to be relative,
# because Qt splits this value at colons
os.environ.setdefault(
    "QT_QPA_PLATFORM",
    f"offscreen:configfile={os.path.relpath(Path(__file__).with_name('demo-screen.json'))}",
)
os.environ.setdefault("QT_SCALE_FACTOR", "2")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QPoint, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QApplication

from patch2repo import cleanup
from patch2repo.app import configure
from patch2repo.components import ROLE_LABEL, mono
from patch2repo.dialogs import CleanupDialog, SettingsDialog, ShortcutsDialog, UpdateDialog
from patch2repo.engine import Engine
from patch2repo.history import HistoryDialog
from patch2repo.storage import HistoryEntry, Store
from patch2repo.theme import C
from patch2repo.updates import Incoming, UpdateState
from patch2repo.window import TAB_COMMIT, TAB_NOTES, MainWindow

FILES = {
    "src/ring_buffer.hpp": """#pragma once

#include <array>
#include <cstddef>
#include <optional>

template <typename T, std::size_t Capacity>
class RingBuffer {
public:
    // Adds a value. Returns false when the buffer is full.
    bool push(const T& value) {
        if (count == Capacity)
            return false;
        items[head] = value;
        head = (head + 1) % Capacity;
        ++count;
        return true;
    }

    std::optional<T> pop() {
        if (count == 0)
            return std::nullopt;
        T value = items[tail];
        tail = (tail + 1) % Capacity;
        --count;
        return value;
    }

    std::size_t size() const { return count; }

private:
    std::array<T, Capacity> items{};
    std::size_t head = 0;
    std::size_t tail = 0;
    std::size_t count = 0;
};
""",
    "src/sensor_hub.cpp": """#include "ring_buffer.hpp"
#include "sensor_hub.hpp"

#include <chrono>

namespace hub {

static RingBuffer<Sample, 256> pending;

void SensorHub::record(const Sample& sample) {
    if (!pending.push(sample))
        ++dropped;
}

std::vector<Sample> SensorHub::drain() {
    std::vector<Sample> out;
    while (auto sample = pending.pop())
        out.push_back(*sample);
    return out;
}

double SensorHub::average(Channel channel) const {
    double sum = 0.0;
    int seen = 0;
    for (const auto& sample : history) {
        if (sample.channel != channel)
            continue;
        sum += sample.value;
        ++seen;
    }
    return sum / seen;
}

}  // namespace hub
""",
    "tools/export_csv.py": '''"""Export drained sensor samples for spreadsheets."""

import json
import sys
from pathlib import Path


def export(source: Path, target: Path) -> int:
    samples = json.loads(source.read_text())
    lines = []
    for sample in samples:
        lines.append(f"{sample['time']},{sample['channel']},{sample['value']}")
    target.write_text("\\n".join(lines))
    return len(lines)


if __name__ == "__main__":
    count = export(Path(sys.argv[1]), Path(sys.argv[2]))
    print(f"exported {count} samples")
''',
    "README.md": """# Sensor hub

Collects samples from several sensors and hands them to the UI in batches.

## Use

1. Create a `SensorHub`.
2. Call `record` for every sample.
3. Call `drain` once per frame.

> `record` and `drain` must run on the same thread.

| Setting | Default | Meaning |
| --- | ---: | --- |
| Capacity | 256 | Samples kept before new ones are dropped |

## Build

```sh
cmake -S . -B build
cmake --build build
```
""",
    "CMakeLists.txt": """cmake_minimum_required(VERSION 3.24)
project(sensor_hub LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)

add_library(sensor_hub src/sensor_hub.cpp)
target_include_directories(sensor_hub PUBLIC src)
""",
}

CHANGED = {
    "src/ring_buffer.hpp": FILES["src/ring_buffer.hpp"]
    .replace("#include <cstddef>\n", "#include <cstddef>\n#include <mutex>\n")
    .replace(
        "    bool push(const T& value) {\n        if (count == Capacity)",
        "    bool push(const T& value) {\n        std::scoped_lock lock(guard);\n        if (count == Capacity)",
    )
    .replace(
        "    std::optional<T> pop() {\n        if (count == 0)",
        "    std::optional<T> pop() {\n        std::scoped_lock lock(guard);\n        if (count == 0)",
    )
    .replace(
        "    std::size_t size() const { return count; }",
        "    std::size_t size() const {\n        std::scoped_lock lock(guard);\n        return count;\n    }",
    )
    .replace(
        "    std::size_t count = 0;\n",
        "    std::size_t count = 0;\n    // shared by the sensor thread and the UI\n"
        "    mutable std::mutex guard;\n",
    ),
    "src/sensor_hub.cpp": FILES["src/sensor_hub.cpp"]
    .replace(
        "    if (!pending.push(sample))\n        ++dropped;",
        "    history.push_back(sample);\n    if (!pending.push(sample))\n        dropped.fetch_add(1, std::memory_order_relaxed);",
    )
    .replace(
        "    return sum / seen;",
        "    return seen ? sum / seen : 0.0;",
    ),
    "tools/export_csv.py": '''"""Export drained sensor samples for spreadsheets."""

import csv
import json
import sys
from pathlib import Path

FIELDS = ("time", "channel", "value")


def export(source: Path, target: Path) -> int:
    samples = json.loads(source.read_text(encoding="utf-8"))
    with target.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()  # spreadsheets need the column names
        writer.writerows(samples)
    return len(samples)


if __name__ == "__main__":
    count = export(Path(sys.argv[1]), Path(sys.argv[2]))
    print(f"exported {count} samples")
''',
    "CMakeLists.txt": FILES["CMakeLists.txt"]
    + """
enable_testing()
add_executable(ring_buffer_tests tests/ring_buffer_tests.cpp)
target_link_libraries(ring_buffer_tests PRIVATE sensor_hub)
add_test(NAME ring_buffer COMMAND ring_buffer_tests)
""",
    "README.md": FILES["README.md"]
    .replace("in batches.", "in batches. Recording is **thread safe**.")
    .replace(
        "> `record` and `drain` must run on the same thread.",
        "> `record` may run on a sensor thread while the UI calls `drain`.",
    )
    .replace(
        "are dropped |\n",
        "are dropped |\n| Dropped | 0 | Counts samples that did not fit |\n",
    )
    .replace("cmake --build build\n", "cmake --build build\nctest --test-dir build\n"),
    "tests/ring_buffer_tests.cpp": """#include "ring_buffer.hpp"

#include <cassert>

int main() {
    RingBuffer<int, 2> buffer;
    assert(buffer.push(1));
    assert(buffer.push(2));
    assert(!buffer.push(3));
    assert(buffer.pop() == 1);
    assert(buffer.push(3));
    assert(buffer.pop() == 2);
    assert(buffer.pop() == 3);
    assert(!buffer.pop());
}
""",
}

PACKER = {
    "packer/pack.py": '''"""Pack loose assets into one archive."""

import zipfile
from pathlib import Path


def pack(folder: Path, target: Path) -> int:
    count = 0
    with zipfile.ZipFile(target, "w") as archive:
        for path in folder.rglob("*"):
            archive.write(path, path.relative_to(folder))
            count += 1
    return count
''',
}

PACKER_CHANGED = {
    "packer/pack.py": '''"""Pack loose assets into one archive."""

import zipfile
from pathlib import Path

SKIP = {".DS_Store", "Thumbs.db"}


def pack(folder: Path, target: Path) -> int:
    count = 0
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(folder.rglob("*")):
            if path.is_dir() or path.name in SKIP:
                continue
            archive.write(path, path.relative_to(folder).as_posix())
            count += 1
    return count
''',
}

REPORT = {
    "schema": 1,
    "title": "Thread-safe ring buffer and cleaner asset packs",
    "status": {"state": "done"},
    "repositories": [
        {"name": "sensor-hub", "patch": "01-sensor-hub.patch"},
        {"name": "asset-packer", "patch": "02-asset-packer.patch"},
    ],
    "attention": [
        {
            "level": "required",
            "text": "Re-run CMake so the new `ring_buffer_tests` target appears.",
            "command": "cmake -S . -B build",
        },
        {
            "level": "recommended",
            "text": "Run the tests after building.",
            "command": "ctest --test-dir build -C Debug",
        },
    ],
    "summary": [
        {
            "label": "sensor-hub",
            "text": "`RingBuffer` locks a mutex in `push`, `pop` and `size`, so the hub can record from a sensor thread.",
        },
        {
            "label": "sensor-hub",
            "text": "`SensorHub::average` returns 0 for a channel without samples instead of dividing by zero.",
        },
        {
            "label": "asset-packer",
            "text": "Packs are compressed and sorted, and skip folders and system files.",
        },
    ],
    "problems": [],
    "checks": [
        {"name": "Patches apply cleanly", "result": "passed"},
        {"name": "Unit tests (4)", "result": "passed"},
        {"name": "Windows build", "result": "skipped", "note": "No MSVC in the build sandbox."},
    ],
    "commits": [
        {
            "patch": "01-sensor-hub.patch",
            "message": "Make the ring buffer thread safe\n\nThe hub records samples from the sensor thread while the UI drains them, so push, pop and size now share one mutex. average() no longer divides by zero for an empty channel, and the exporter writes real CSV with a header.",
        },
        {
            "patch": "02-asset-packer.patch",
            "message": "Compress packs and skip system files\n\nPacks were stored uncompressed, in file system order and with folder entries and Thumbs.db files inside. They are now deflated, sorted and limited to real assets.",
        },
    ],
}

ONE_CLICK = (
    "confirm_when_reviewed",
    "commit_after_apply",
    "push_after_commit",
    "close_after_apply",
)
# (days ago, patch, repository, title, commit, subject, pushed, undone)
EARLIER = (
    (0.1, "game-tools", "Faster texture import", "4c19e02", "Import textures in parallel", 1, 0),
    (1, "shader-lab", "Preview on two screens", "b7730fd", "Remember the preview window", 1, 0),
    (1.2, "shader-lab", "Preview on two screens", "", "", 0, 1),
    (3, "notes-cli", "Search in archived notes", "91ae6c4", "Search archived notes too", 0, 0),
    (9, "dotfiles", "Shorter prompt", "0de85b1", "Shorten the prompt", 1, 0),
    (16, "build-scripts", "Reuse the compiler cache", "e2f4a90", "Keep the cache in CI", 1, 0),
)
OTHER_REPOS = ("game-tools", "notes-cli", "shader-lab", "dotfiles", "build-scripts")


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True).stdout


def make_repo(folder: Path, name: str, files: dict) -> Path:
    repo = folder / name
    repo.mkdir(parents=True)
    git(repo, "init", "-q", "--initial-branch=main")
    for key, value in (
        ("commit.gpgSign", "false"),
        ("core.autocrlf", "false"),
        ("user.name", "Demo"),
        ("user.email", "demo@example.invalid"),
        ("core.hooksPath", str(folder.parent / "empty-hooks")),
    ):
        git(repo, "config", key, value)
    for path, text in files.items():
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "sample")
    return repo


def changed_patch(repo: Path, changes: dict) -> bytes:
    for path, text in changes.items():
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    git(repo, "add", "-N", ".")
    data = git(repo, "diff", "--binary")
    git(repo, "reset", "-q")
    git(repo, "checkout", "-q", "--", ".")
    git(repo, "clean", "-fdq")
    return data


def build(folder: Path):
    (folder / "empty-hooks").mkdir()
    hub = make_repo(folder / "dev", "sensor-hub", FILES)
    git(hub, "checkout", "-q", "-b", "feature/thread-safe-buffer")
    packer = make_repo(folder / "dev", "asset-packer", PACKER)
    bundle = folder / "downloads" / "thread-safe-buffer.zip"
    bundle.parent.mkdir(parents=True)
    data = json.dumps(REPORT).replace("<", "\\u003c")
    with zipfile.ZipFile(bundle, "w") as archive:
        archive.writestr(
            "__README.html",
            f'<!doctype html><script type="application/json" id="report-data">{data}</script>',
        )
        archive.writestr("01-sensor-hub.patch", changed_patch(hub, CHANGED))
        archive.writestr("02-asset-packer.patch", changed_patch(packer, PACKER_CHANGED))
    others = [make_repo(folder / "dev", n, {"README.md": f"# {n}\n"}) for n in OTHER_REPOS]
    return hub, packer, bundle, others


def main():
    output = Path(sys.argv[1] if len(sys.argv) > 1 else "docs/images").resolve()
    output.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    configure(app)
    with tempfile.TemporaryDirectory(prefix="patch2repo-demo-") as temporary:
        folder = Path(temporary)
        hub_repo, packer, bundle, others = build(folder)
        remote = folder / "remote.git"
        git(packer, "init", "-q", "--bare", str(remote))
        git(packer, "remote", "add", "origin", str(remote))
        git(packer, "push", "-qu", "origin", "main")
        push = Engine.push

        def slow_push(engine, root, *branch):
            time.sleep(3)
            return push(engine, root, *branch)

        Engine.push = slow_push
        store = Store(folder / "settings")
        for repo in (*others[:3], packer, hub_repo, *others[3:]):
            store.remember(repo)
        store.set("font_size", 11)
        window = MainWindow(store, [str(bundle)])
        window.resize(1440, 860)
        window.show()
        shots = []
        state = {"step": 0}

        def label_paths():
            for tab in window.tabs():
                tab.splitter.setSizes([300, 1140])
                for i in range(tab.repos.count()):
                    path = Path(tab.repos.itemData(i))
                    tab.repos.setItemData(i, f"C:\\dev\\{path.name}", ROLE_LABEL)
                tab.repos.update()

        def save(name, widget=window):
            label_paths()
            QApplication.processEvents()
            target = output / name
            widget.grab().save(str(target))
            shots.append(target)

        def save_popup(name, popup):
            """The window with a popup on top, which is a window of its own."""
            label_paths()
            QApplication.processEvents()
            image = window.grab()
            painter = QPainter(image)
            painter.drawPixmap(popup.pos() - window.pos(), popup.grab())
            painter.end()
            target = output / name
            image.save(str(target))
            shots.append(target)

        def spot(tab, needle, name):
            """Row and column of a name in the new version."""
            for row, line in enumerate(tab.diff.right.lines):
                if needle in line.text:
                    return row, line.text.index(needle) + needle.index(name)
            raise ValueError(needle)

        def save_comments(tab):
            tools = tab.tools
            row, _ = spot(tab, "dropped.fetch_add", "dropped")
            tools.write_remark(True, row)
            box = tools._remark_popup
            box.editor.setPlainText("Why relaxed? The UI reads this value too.")
            save_popup("comments.png", box)
            box.cancel()

        def save_cleanup(tab):
            dialog = CleanupDialog(tab, cleanup.find(tab.review), tab._current)
            dialog.patch_chip.click()
            dialog.show()
            save("cleanup.png", dialog)
            dialog.close()

        def save_once(tab):
            window.set_commits_elsewhere(tab.target(), True)
            QApplication.processEvents()
            save("once.png", tab.dock)
            window.set_commits_elsewhere(tab.target(), False)

        def save_history():
            now = time.time()
            for days, repo, title, commit, subject, pushed, undone in EARLIER:
                store.add_history(
                    HistoryEntry(
                        now - days * 86400,
                        f"{repo}.patch",
                        str(folder / "dev" / repo),
                        title=title,
                        branch="main",
                        files=("src/main.cpp", "README.md"),
                        added=42,
                        removed=17,
                        commit_id=commit,
                        subject=subject,
                        pushed=bool(pushed),
                        undone=bool(undone),
                    )
                )
            dialog = HistoryDialog(window)
            dialog.show()
            deadline = time.monotonic() + 20
            while dialog.busy() and time.monotonic() < deadline:
                QApplication.processEvents()
            save("history.png", dialog)
            dialog.close()

        def save_steps(name, tab):
            """The window with a number on each control of the usual workflow."""
            label_paths()
            QApplication.processEvents()
            image = window.grab()
            painter = QPainter(image)
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setFont(mono(12, True))
            anchors = (
                tab.next_change.mapTo(window, tab.next_change.rect().topRight()),
                tab.ack.mapTo(window, QPoint(-18, tab.ack.height() // 2)),
                tab.apply_button.mapTo(window, tab.apply_button.rect().topRight()),
            )
            for number, center in enumerate(anchors, 1):
                badge = QRectF(center.x() - 13, center.y() - 13, 26, 26)
                painter.setPen(QColor(C.VOID))
                painter.setBrush(QColor(C.AMBER))
                painter.drawEllipse(badge)
                painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, str(number))
            painter.end()
            target = output / name
            image.save(str(target))
            shots.append(target)

        def save_dialogs():
            shortcuts = ShortcutsDialog(window, window.shortcut_steps(), window.shortcut_columns())
            shortcuts.show()
            save("shortcuts.png", shortcuts)
            shortcuts.close()
            settings = SettingsDialog(window, "Commit")
            for key in ONE_CLICK:
                settings.options[key].setChecked(True)
            settings.show()
            save("settings.png", settings)
            settings.close()
            incoming = UpdateState(
                Path("shop-api"),
                "behind",
                "main",
                "origin/main",
                behind=2,
                commits=(
                    Incoming("8f41c2e", "Mira", "Round prices to whole cents"),
                    Incoming("1d90ab7", "Jonas", "Log failed payments"),
                ),
            )
            question = UpdateDialog(window, "apply", [(incoming, "", [])])
            question.show()
            save("update.png", question)
            question.close()

        def tick():
            tabs = window.tabs()
            if len(tabs) < 2 or (state["step"] != 4 and not window.idle()):
                return
            if not all(t.review and t.diff.rendered.left for t in tabs):
                return
            hub, packs = tabs
            step = state["step"]
            if step == 0:
                window.select_tab(hub)
                files = hub.patch.files
                hub._select_file(next(i for i, c in enumerate(files) if c.path.endswith(".hpp")))
                state["step"] = 1
            elif step == 1:
                hub.diff.navigate(1)
                save("review.png")
                hub.set_page(TAB_NOTES)
                save("notes.png")
                hub.set_page(0)
                hub._select_file(
                    next(i for i, c in enumerate(hub.patch.files) if c.path == "README.md")
                )
                state["step"] = 1.5
            elif step == 1.5:
                hub.diff.navigate(1)
                save("markdown.png")
                hub.edit_result()
                save("markdown-edit.png")
                hub.cancel_edit(ask=False)
                files = hub.patch.files
                hub._select_file(next(i for i, c in enumerate(files) if c.path.endswith("hub.cpp")))
                state["step"] = 1.6
            elif step == 1.6:
                hub.diff.navigate(1)
                hub.tools.look_up("references", True, *spot(hub, "pending.push", "push"))
                state["step"] = 1.7
            elif step == 1.7:
                popup = hub.tools.popup
                if popup.found is None or popup.pages.currentIndex() != 0:
                    return
                save_popup("references.png", popup)
                popup.close()
                save_comments(hub)
                save_cleanup(hub)
                for key in ONE_CLICK:
                    window.set_option(key, True)
                for tab in tabs:
                    for i in range(len(tab.patch.files)):
                        tab._set_reviewed(i, True)
                files = hub.patch.files
                hub._select_file(next(i for i, c in enumerate(files) if c.path.endswith(".cpp")))
                state["step"] = 2
            elif step == 2:
                save_steps("steps.png", hub)
                save_once(hub)
                for key in ONE_CLICK:
                    window.set_option(key, False)
                save_dialogs()
                window.select_tab(packs)
                packs.apply()
                state["step"] = 3
            elif step == 3 and packs._applied:
                packs.set_page(TAB_COMMIT)
                save("commit.png")
                packs.set_page(0)
                window.set_option("push_after_commit", True)
                packs.commit()
                state["step"] = 4
            elif step == 4 and packs._doing == "push" and packs.status.elapsed.text():
                save("push.png")
                state["step"] = 5
            elif step == 5 and packs.stage == "pushed":
                window.set_option("push_after_commit", False)
                window.select_tab(hub)
                hub.ack.setChecked(True)
                hub.apply()
                state["step"] = 6
            elif step == 6 and hub.stage == "committed":
                save("todo.png")
                save_history()
                timer.stop()
                window.close()
                app.quit()

        timer = QTimer(window)
        timer.timeout.connect(tick)
        timer.start(120)
        QTimer.singleShot(60000, app.quit)
        app.exec()
    if len(shots) < 16:
        print("Screenshot capture did not complete.", file=sys.stderr)
        return 1
    for shot in shots:
        print(f"Saved {shot}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
