"""Desktop integration helpers: title bars, Explorer, and opening files in an editor."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

APP_ID = "Patch2Repo.Desktop"


def shorten_waits() -> bool:
    """Windows rounds short waits up to about 15 ms, also those of a thread that waits for its
    turn. This lets them end on time until the process ends."""
    if sys.platform != "win32":
        return False
    import ctypes

    try:
        return ctypes.WinDLL("winmm").timeBeginPeriod(1) == 0
    except (OSError, AttributeError):
        return False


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
LABELS = dict(PRESETS)
DETECTED = ("vscode", "visualstudio", "notepadpp")


def _program_dirs() -> list[Path]:
    keys = ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")
    found = [Path(os.environ[k]) for k in keys if os.environ.get(k)]
    if os.environ.get("LOCALAPPDATA"):
        found.append(Path(os.environ["LOCALAPPDATA"]) / "Programs")
    return found


def _first(paths) -> str | None:
    for path in paths:
        if path and Path(path).is_file():
            return str(path)
    return None


def _clean_path(value: str) -> str:
    """Registry values may hold quotes, an icon index or environment variables."""
    value = os.path.expandvars(value.strip())
    if value.startswith('"'):
        value = value[1:].split('"', 1)[0]
    elif "," in value and value.rsplit(",", 1)[1].strip().lstrip("-").isdigit():
        value = value.rsplit(",", 1)[0]
    return value.strip()


def _registry(subkeys: tuple[str, ...], value: str = "") -> list[str]:
    if sys.platform != "win32":
        return []
    import winreg

    found = []
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            for subkey in subkeys:
                try:
                    with winreg.OpenKey(hive, subkey, 0, winreg.KEY_READ | view) as key:
                        data, _ = winreg.QueryValueEx(key, value)
                except OSError:
                    continue
                if isinstance(data, str) and data.strip():
                    found.append(_clean_path(data))
    return found


def _uninstall_entries(prefix: str) -> list[str]:
    """Install folders and icons of programs whose uninstall entry starts with prefix."""
    if sys.platform != "win32":
        return []
    import winreg

    found = []
    base = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                root = winreg.OpenKey(hive, base, 0, winreg.KEY_READ | view)
            except OSError:
                continue
            with root:
                for index in range(4096):
                    try:
                        name = winreg.EnumKey(root, index)
                    except OSError:
                        break
                    try:
                        with winreg.OpenKey(root, name) as entry:
                            title, _ = winreg.QueryValueEx(entry, "DisplayName")
                            if not isinstance(title, str) or not title.startswith(prefix):
                                continue
                            for value in ("DisplayIcon", "InstallLocation"):
                                try:
                                    data, _ = winreg.QueryValueEx(entry, value)
                                except OSError:
                                    continue
                                if isinstance(data, str) and data.strip():
                                    found.append(_clean_path(data))
                    except OSError:
                        continue
    return found


def _executables(candidates, exe: str) -> list[Path]:
    """Accept either the executable itself or the folder that contains it."""
    result = []
    for value in candidates:
        if not value:
            continue
        path = Path(value)
        result.append(path / exe if path.suffix.lower() != ".exe" else path)
    return [p for p in result if p.name.lower() == exe.lower()]


def _find_vscode() -> str | None:
    exe = "Code.exe" if sys.platform == "win32" else "code"
    found = [p / "Microsoft VS Code" / exe for p in _program_dirs()]
    found += _executables(_uninstall_entries("Microsoft Visual Studio Code"), exe)
    command = shutil.which("code")
    if command and sys.platform == "win32":
        # PATH holds bin\code.cmd, the editor is one folder up
        found.append(Path(command).resolve().parent.parent / exe)
    elif command:
        found.append(Path(command))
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
    exe = "notepad++.exe"
    app_paths = r"Software\Microsoft\Windows\CurrentVersion\App Paths\notepad++.exe"
    found = _executables(_registry((app_paths,)), exe)
    found += _executables(_registry((r"Software\Notepad++",)), exe)
    found += _executables(_uninstall_entries("Notepad++"), exe)
    command = shutil.which("notepad++")
    if command:
        found.append(Path(command))
    found += [p / "Notepad++" / exe for p in _program_dirs()]
    home = Path(os.environ.get("USERPROFILE") or Path.home())
    found.append(home / "scoop/apps/notepadplusplus/current" / exe)
    return _first(found)


def _system_editor() -> Editor | None:
    if sys.platform == "win32":
        notepad = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/notepad.exe"
        return Editor("system", "Notepad", str(notepad), ("{file}",)) if notepad.is_file() else None
    for name in ("gnome-text-editor", "gedit", "kate", "mousepad", "xed"):
        path = shutil.which(name)
        if path:
            return Editor("system", name, path, ("{file}",))
    return None


_found: dict[str, str] = {}


def detect(key: str) -> str | None:
    """Find an installed editor. Hits are remembered while they exist, misses are not,
    so an editor installed while the app runs is still found."""
    finders = {
        "vscode": _find_vscode,
        "visualstudio": _find_visual_studio,
        "notepadpp": _find_notepadpp,
    }
    cached = _found.get(key)
    if cached and Path(cached).is_file():
        return cached
    result = finders[key]() if key in finders else None
    if result:
        _found[key] = result
    return result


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


ARGUMENTS = {
    "vscode": ("--goto", "{file}:{line}"),
    # the command only works while Visual Studio is not running yet, see visualstudio.py
    "visualstudio": ("/edit", "{file}", "/command", "Edit.GoTo {line}"),
    "notepadpp": ("-n{line}", "{file}"),
}
# how other editors take a line number, for a custom command that is just a program
KNOWN_PROGRAMS = {
    **dict.fromkeys(
        ("code", "code - insiders", "codium", "vscodium", "cursor", "windsurf"), ARGUMENTS["vscode"]
    ),
    **dict.fromkeys(("sublime_text", "subl", "zed"), ("{file}:{line}",)),
    **dict.fromkeys(
        ("rider64", "clion64", "pycharm64", "idea64", "webstorm64", "phpstorm64", "studio64"),
        ("--line", "{line}", "{file}"),
    ),
    **dict.fromkeys(("notepad2", "notepad3", "notepad4"), ("/g", "{line}", "{file}")),
    "emeditor": ("/l", "{line}", "{file}"),
    "gvim": ("+{line}", "{file}"),
    "kate": ("-l", "{line}", "{file}"),
    "notepad++": ARGUMENTS["notepadpp"],
    "devenv": ARGUMENTS["visualstudio"],
}


def resolve_editor(preset: str, custom: str = "", paths: dict | None = None) -> Editor | None:
    """Return the configured editor, or None when nothing suitable is installed.

    A program path chosen in Settings wins over detection for its editor."""
    if preset == "custom":
        parts = split_command(custom)
        if not parts:
            return None
        program = Path(parts[0])
        if program.suffix.lower() in (".bat", ".cmd"):
            raise ValueError("Use an .exe for the editor command, not a batch file.")
        if len(parts) == 1:
            name = PureWindowsPath(parts[0]).name.casefold().removesuffix(".exe")
            parts.extend(KNOWN_PROGRAMS.get(name, ("{file}",)))
        elif "{file}" not in custom:
            parts.append("{file}")
        return Editor("custom", "Custom command", parts[0], tuple(parts[1:]))
    chosen = paths if isinstance(paths, dict) else {}
    order = DETECTED if preset == "auto" else (preset,)
    for key in order:
        if key not in ARGUMENTS:
            continue
        saved = chosen.get(key)
        executable = saved if isinstance(saved, str) and Path(saved).is_file() else detect(key)
        if executable:
            return Editor(key, LABELS[key], executable, ARGUMENTS[key])
    if preset in ("auto", "system"):
        return _system_editor()
    return None


def missing_editor_message(preset: str) -> str:
    if preset in ARGUMENTS:
        return f"{LABELS[preset]} was not found. Choose its program file in Settings."
    return "No editor was found. Choose one in Settings."


def open_in_editor(editor: Editor, file: Path, line: int = 1, root: Path | None = None) -> bool:
    """Open a file and tell whether the editor was asked to go to the line."""
    program = PureWindowsPath(editor.executable).name.casefold()
    if program.removesuffix(".exe") == "devenv":
        from .visualstudio import open_at

        reached = open_at(file, line, root)
        if reached:
            return reached == "line"
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    subprocess.Popen(
        editor.command(file, line),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=flags,
        close_fds=True,
    )
    return any("{line}" in part for part in editor.arguments)
