"""Render README screenshots of the real UI against disposable sample repositories.

Usage: python scripts/demo.py [output-folder]   (default: docs/images)
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_SCALE_FACTOR", "2")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from patchtorepo.app import configure
from patchtorepo.components import ROLE_LABEL
from patchtorepo.storage import Store
from patchtorepo.window import TAB_NOTES, MainWindow

FILES = {
    "src/ring_buffer.hpp": """#pragma once

#include <array>
#include <cstddef>
#include <optional>

template <typename T, std::size_t Capacity>
class RingBuffer {
public:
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
        "    std::size_t count = 0;\n    mutable std::mutex guard;\n",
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
        writer.writeheader()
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

REPORT = {
    "schema": 1,
    "title": "Make the sample ring buffer thread safe",
    "status": {"state": "done"},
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
            "text": "`RingBuffer` locks a mutex in `push`, `pop` and `size`, so the hub can record from a sensor thread."
        },
        {
            "text": "`SensorHub::average` returns 0 for a channel without samples instead of dividing by zero."
        },
        {"text": "The CSV exporter writes a header row and UTF-8 through the `csv` module."},
    ],
    "problems": [],
    "checks": [
        {"name": "Patches apply cleanly", "result": "passed"},
        {"name": "Unit tests (4)", "result": "passed"},
        {"name": "Windows build", "result": "skipped", "note": "No MSVC in the build sandbox."},
    ],
    "commits": [
        {
            "patch": "sensor-hub.patch",
            "message": "Make the ring buffer thread safe\n\nThe hub records samples from the sensor thread while the UI drains them, so push, pop and size now share one mutex. average() no longer divides by zero for an empty channel, and the exporter writes real CSV with a header.",
        }
    ],
}

OTHER_REPOS = ("game-tools", "notes-cli", "shader-lab", "asset-packer", "dotfiles", "build-scripts")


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
        ("core.hooksPath", str(folder / "empty-hooks")),
    ):
        git(repo, "config", key, value)
    for path, text in files.items():
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "sample")
    return repo


def build(folder: Path):
    (folder / "empty-hooks").mkdir()
    repo = make_repo(folder / "dev", "sensor-hub", FILES)
    git(repo, "checkout", "-q", "-b", "feature/thread-safe-buffer")
    for path, text in CHANGED.items():
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    git(repo, "add", "-N", ".")
    bundle = folder / "downloads/sensor-hub-fix"
    bundle.mkdir(parents=True)
    patch = bundle / "sensor-hub.patch"
    patch.write_bytes(git(repo, "diff", "--binary"))
    git(repo, "reset", "-q")
    git(repo, "checkout", "-q", "--", ".")
    shutil.rmtree(repo / "tests")
    data = json.dumps(REPORT).replace("<", "\\u003c")
    (bundle / "__README.html").write_text(
        f'<!doctype html><script type="application/json" id="report-data">{data}</script>',
        encoding="utf-8",
    )
    others = []
    for name in OTHER_REPOS:
        others.append(make_repo(folder / "dev", name, {"README.md": f"# {name}\n"}))
    return repo, patch, others


def main():
    output = Path(sys.argv[1] if len(sys.argv) > 1 else "docs/images").resolve()
    output.mkdir(parents=True, exist_ok=True)
    app = QApplication([])
    configure(app)
    with tempfile.TemporaryDirectory(prefix="patchtorepo-demo-") as temporary:
        folder = Path(temporary)
        repo, patch, others = build(folder)
        store = Store(folder / "settings")
        for other in others[:3]:
            store.remember(other)
        store.remember(repo)
        for other in others[3:]:
            store.remember(other)
        store.set("font_size", 10)
        window = MainWindow(store, str(patch))
        window.resize(1440, 860)
        window.splitter.setSizes([300, 1140])
        window.show()
        shots = []
        state = {"step": 0}

        def label_paths():
            for i in range(window.repos.count()):
                path = Path(window.repos.itemData(i))
                window.repos.setItemData(i, f"C:\\dev\\{path.name}", ROLE_LABEL)
            window.repos.update()

        def save(name):
            label_paths()
            QApplication.processEvents()
            image = window.grab()
            target = output / name
            image.save(str(target))
            shots.append(target)

        def tick():
            if not window.idle() or not window.review or not window.diff.rendered.left:
                return
            step = state["step"]
            if step == 0:
                index = next(
                    i
                    for i, c in enumerate(window.patch.files)
                    if c.path.endswith("ring_buffer.hpp")
                )
                window._select_file(index)
                state["step"] = 1
            elif step == 1:
                window.diff.navigate(1)
                save("review.png")
                state["step"] = 2
            elif step == 2:
                window.tabs.setCurrentIndex(TAB_NOTES)
                save("notes.png")
                window.tabs.setCurrentIndex(0)
                index = next(
                    i for i, c in enumerate(window.patch.files) if c.path.endswith("export_csv.py")
                )
                window._select_file(index)
                state["step"] = 3
            elif step == 3:
                for i in range(len(window.patch.files)):
                    window._set_reviewed(i, True)
                window.ack.setChecked(True)
                save("ready.png")
                timer.stop()
                window.close()
                app.quit()

        timer = QTimer(window)
        timer.timeout.connect(tick)
        timer.start(120)
        QTimer.singleShot(30000, app.quit)
        app.exec()
    if len(shots) < 3:
        print("Screenshot capture did not complete.", file=sys.stderr)
        return 1
    for shot in shots:
        print(f"Saved {shot}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
