"""Desktop integration helpers: title bars, Explorer, and opening files in an editor."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

APP_ID = "PatchToRepo.Desktop"


def set_app_id() -> None:
    """Group taskbar buttons under the app's own icon instead of pythonw's."""
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except (AttributeError, OSError):
            pass


def style_title_bar(widget, caption: str, border: str, text: str) -> None:
    """Dark caption on Windows 10 1809+, themed caption/border colors on Windows 11."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        hwnd = wintypes.HWND(int(widget.winId()))
        dwm = ctypes.windll.dwmapi

        def colorref(value: str) -> ctypes.c_uint:
            r, g, b = (int(value[i : i + 2], 16) for i in (1, 3, 5))
            return ctypes.c_uint(r | g << 8 | b << 16)

        dark = ctypes.c_int(1)
        for attribute in (20, 19):
            if not dwm.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(dark), 4):
                break
        for attribute, value in ((35, caption), (34, border), (36, text)):
            color = colorref(value)
            dwm.DwmSetWindowAttribute(hwnd, attribute, ctypes.byref(color), 4)
    except (AttributeError, OSError, ValueError):
        pass


def nearest_existing(path: Path) -> Path | None:
    for candidate in (path, *path.parents):
        if candidate.exists():
            return candidate
    return None


def reveal(path: Path) -> bool:
    """Select a file in Explorer, or open the closest existing folder."""
    target = nearest_existing(path)
    if target is None:
        return False
    if sys.platform == "win32":
        flags = subprocess.CREATE_NO_WINDOW
        explorer = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "explorer.exe"
        if target.is_file():
            subprocess.Popen([str(explorer), "/select,", str(target)], creationflags=flags)
        else:
            subprocess.Popen([str(explorer), str(target)], creationflags=flags)
        return True
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices

    folder = target if target.is_dir() else target.parent
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))


@dataclass(frozen=True)
class Editor:
    key: str
    label: str
    executable: str
    arguments: tuple[str, ...]

    def command(self, file: Path, line: int) -> list[str]:
        values = {"file": str(file), "line": str(max(1, line))}
        return [self.executable, *(a.format(**values) for a in self.arguments)]


PRESETS = (
    ("auto", "Auto (best available)"),
    ("vscode", "Visual Studio Code"),
    ("visualstudio", "Visual Studio"),
    ("notepadpp", "Notepad++"),
    ("system", "System text editor"),
    ("custom", "Custom command"),
)


def _program_dirs() -> list[Path]:
    keys = ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")
    return [Path(os.environ[k]) for k in keys if os.environ.get(k)]


def _first(paths) -> str | None:
    return next((str(p) for p in paths if p and Path(p).is_file()), None)


def _find_vscode() -> str | None:
    found = [p / "Microsoft VS Code/Code.exe" for p in _program_dirs()]
    found += [p / "Programs/Microsoft VS Code/Code.exe" for p in _program_dirs()]
    if sys.platform != "win32":
        found.append(shutil.which("code"))
    return _first(found)


def _find_visual_studio() -> str | None:
    if sys.platform != "win32":
        return None
    base = os.environ.get("ProgramFiles(x86)") or os.environ.get("ProgramFiles")
    vswhere = Path(base or "") / "Microsoft Visual Studio/Installer/vswhere.exe"
    if vswhere.is_file():
        try:
            result = subprocess.run(
                [str(vswhere), "-latest", "-prerelease", "-property", "productPath"],
                capture_output=True,
                timeout=10,
                creationflags=subprocess.CREATE_NO_WINDOW,
                check=False,
            )
            path = result.stdout.decode("utf-8", "replace").strip().splitlines()
            if result.returncode == 0 and path and path[0].lower().endswith("devenv.exe"):
                return _first([path[0]])
        except (OSError, subprocess.SubprocessError):
            pass
    return None


def _find_notepadpp() -> str | None:
    return _first(p / "Notepad++/notepad++.exe" for p in _program_dirs())


def _system_editor() -> Editor | None:
    if sys.platform == "win32":
        notepad = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/notepad.exe"
        return Editor("system", "Notepad", str(notepad), ("{file}",)) if notepad.is_file() else None
    for name in ("gnome-text-editor", "gedit", "kate", "mousepad", "xed"):
        path = shutil.which(name)
        if path:
            return Editor("system", name, path, ("{file}",))
    return None


def split_command(template: str) -> list[str]:
    """Split a command line on spaces outside double quotes; quotes are removed."""
    parts, current, quoted, started = [], [], False, False
    for char in template.strip():
        if char == '"':
            quoted, started = not quoted, True
        elif char.isspace() and not quoted:
            if started:
                parts.append("".join(current))
                current, started = [], False
        else:
            current.append(char)
            started = True
    if quoted:
        raise ValueError("Unbalanced quotes in the editor command.")
    if started:
        parts.append("".join(current))
    return parts


def resolve_editor(preset: str, custom: str = "") -> Editor | None:
    """Return the configured editor, or None when nothing suitable is installed."""
    if preset == "custom":
        parts = split_command(custom)
        if not parts:
            return None
        program = Path(parts[0])
        if program.suffix.lower() in (".bat", ".cmd"):
            raise ValueError("Use an .exe for the editor command, not a batch file.")
        if "{file}" not in custom:
            parts.append("{file}")
        return Editor("custom", "Custom command", parts[0], tuple(parts[1:]))
    finders = {
        "vscode": lambda: (_find_vscode(), "Visual Studio Code", ("--goto", "{file}:{line}")),
        "visualstudio": lambda: (_find_visual_studio(), "Visual Studio", ("/edit", "{file}")),
        "notepadpp": lambda: (_find_notepadpp(), "Notepad++", ("-n{line}", "{file}")),
    }
    order = ("vscode", "visualstudio", "notepadpp") if preset == "auto" else (preset,)
    for key in order:
        if key in finders:
            executable, label, arguments = finders[key]()
            if executable:
                return Editor(key, label, executable, arguments)
    if preset in ("auto", "system"):
        return _system_editor()
    return None


def open_in_editor(editor: Editor, file: Path, line: int = 1) -> None:
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    subprocess.Popen(
        editor.command(file, line),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
        close_fds=True,
    )
