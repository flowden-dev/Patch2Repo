"""Owned per-user Explorer verbs; importing this module has no side effects."""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

EXTENSIONS = (".patch", ".diff", ".mpatch")
VERB = r"Software\Classes\SystemFileAssociations\{extension}\shell\PatchToRepo"
MENU_TEXT = "Review and apply patch…"


@dataclass(frozen=True)
class Installed:
    target: Path
    warnings: tuple[str, ...] = ()


def launch_command(arguments: list[str]) -> str:
    # the placeholder is always quoted; list2cmdline alone would leave it bare
    if any("\x00" in arg or '"' in arg for arg in arguments):
        raise ValueError("Invalid launch path.")
    return subprocess.list2cmdline(arguments) + ' -- "%1"'


def command_paths(command: str) -> list[str]:
    """Program and script paths of a registered command, without the placeholder part."""
    from .desktop import split_command

    parts = split_command(command)
    return parts[: parts.index("--")] if "--" in parts else parts[:1]


def _notify_shell() -> None:
    try:
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)
    except (AttributeError, OSError):
        pass


def _environment_folder(name: str, fallback: Path) -> Path:
    value = os.environ.get(name)
    return Path(value) if value else fallback


def registered_command(extension: str = ".patch") -> str | None:
    if os.name != "nt":
        return None
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            VERB.format(extension=extension) + r"\command",
            0,
            winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
        ) as key:
            value, _ = winreg.QueryValueEx(key, "")
            return value if isinstance(value, str) else None
    except OSError:
        return None


def menu_state() -> tuple[str, str]:
    """(state, sentence) for the Settings dialog."""
    if os.name != "nt":
        return "unsupported", "The Explorer context menu is available on Windows only."
    command = registered_command()
    if not command:
        return "absent", (
            "Not installed. Install it to get Review and apply patch on .patch, .diff and .mpatch "
            "files. Your default program for these files stays unchanged."
        )
    try:
        missing = [p for p in command_paths(command) if not Path(p).is_file()]
    except ValueError:
        missing = [command]
    if missing:
        return "broken", (
            f"Installed, but the program it starts is missing: {missing[0]}. "
            "Choose Install / repair menu to fix it."
        )
    return "installed", (
        "Installed for your Windows account. On Windows 11 it appears under Show more options."
    )


def install_menu(data_dir: Path) -> Installed:
    if os.name != "nt":
        raise OSError("Explorer integration is available on Windows only.")
    import winreg

    # a versioned installation never overwrites a running executable/package
    parent = data_dir / "applications"
    parent.mkdir(parents=True, exist_ok=True)
    target = parent / uuid.uuid4().hex
    try:
        if getattr(sys, "frozen", False):
            source = Path(sys.executable).parent
            target.mkdir()
            shutil.copy2(Path(sys.executable), target / Path(sys.executable).name)
            if (source / "_internal").is_dir():
                shutil.copytree(source / "_internal", target / "_internal")
            executable = target / Path(sys.executable).name
            for name in ("LICENSE", "README.md", "THIRD_PARTY_NOTICES.md"):
                if (source / name).is_file():
                    shutil.copy2(source / name, target / name)
            if (source / "licenses").is_dir():
                shutil.copytree(source / "licenses", target / "licenses")
            arguments = [str(executable)]
            icon = executable
        else:
            package = Path(__file__).resolve().parent
            target.mkdir()
            shutil.copytree(
                package,
                target / "patchtorepo",
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
            launcher = target / "launch.pyw"
            launcher.write_text(
                "from patchtorepo.app import main\nraise SystemExit(main())\n", encoding="utf-8"
            )
            executable = Path(sys.executable).with_name("pythonw.exe")
            if not executable.is_file():
                raise OSError(
                    "pythonw.exe is missing. Install the standard Windows Python distribution."
                )
            arguments = [str(executable), str(launcher)]
            icon = target / "patchtorepo/resources/app.ico"
        command = launch_command(arguments)
    except (OSError, ValueError):
        shutil.rmtree(target, ignore_errors=True)
        raise
    flags = winreg.KEY_WRITE | winreg.KEY_WOW64_64KEY
    for extension in EXTENSIONS:
        base = VERB.format(extension=extension)
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, base, 0, flags) as key:
            winreg.SetValueEx(key, "MUIVerb", 0, winreg.REG_SZ, MENU_TEXT)
            winreg.SetValueEx(key, "Icon", 0, winreg.REG_SZ, f'"{icon}",0')
            # one process per selected file; they hand their paths to the open window's queue
            winreg.SetValueEx(key, "MultiSelectModel", 0, winreg.REG_SZ, "Document")
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, base + r"\command", 0, flags) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, command)
    _notify_shell()
    warnings = []
    try:
        _install_shortcuts(arguments, icon, target)
    except (OSError, subprocess.SubprocessError) as exc:
        warnings.append(f"Start menu shortcuts could not be created: {exc}")
    return Installed(target, tuple(warnings))


def prune_installations(
    data_dir: Path, keep: set[Path] = frozenset(), min_age: float = 600
) -> list[Path]:
    """Delete older application copies. Call only while holding the single-instance lock."""
    folder = data_dir / "applications"
    if not folder.is_dir():
        return []
    commands = [c for c in (registered_command(e) for e in EXTENSIONS) if c]
    running = {Path(sys.executable).resolve(), Path(__file__).resolve()}
    protected = {p.resolve() for p in keep}
    removed = []
    for entry in folder.iterdir():
        if not entry.is_dir() or entry.is_symlink():
            continue
        resolved = entry.resolve()
        try:
            recent = time.time() - entry.stat().st_mtime < min_age
        except OSError:
            continue
        if (
            recent
            or resolved in protected
            or any(entry.name in command for command in commands)
            or any(path.is_relative_to(resolved) for path in running)
        ):
            continue
        staging = entry.with_name(f".{entry.name}.remove")
        try:
            # renaming fails while files inside are in use, so a running copy is never half-deleted
            entry.rename(staging)
        except OSError:
            continue
        shutil.rmtree(staging, ignore_errors=True)
        removed.append(entry)
    return removed


def uninstall_menu() -> None:
    if os.name != "nt":
        raise OSError("Explorer integration is available on Windows only.")
    import winreg

    errors = []
    for extension in EXTENSIONS:
        base = VERB.format(extension=extension)
        for key in (base + r"\command", base):
            try:
                winreg.DeleteKeyEx(winreg.HKEY_CURRENT_USER, key, winreg.KEY_WOW64_64KEY, 0)
            except FileNotFoundError:
                pass
            except OSError as exc:
                errors.append(str(exc))
    _notify_shell()
    try:
        _remove_shortcuts()
    except OSError as exc:
        errors.append(str(exc))
    if errors:
        raise OSError("Some menu entries could not be removed: " + "; ".join(errors))


def shortcut_directory() -> Path:
    appdata = _environment_folder("APPDATA", Path.home() / "AppData/Roaming")
    return appdata / "Microsoft/Windows/Start Menu/Programs/Patch to Repo"


def _install_shortcuts(arguments: list[str], icon: Path, working: Path) -> None:
    import json

    folder = shortcut_directory()
    folder.mkdir(parents=True, exist_ok=True)
    # only static script text enters PowerShell; paths arrive as JSON data on stdin
    script = r"""
$ErrorActionPreference = 'Stop'
$p = [Console]::In.ReadToEnd() | ConvertFrom-Json
$ws = New-Object -ComObject WScript.Shell
foreach ($entry in $p.entries) {
    $link = $ws.CreateShortcut($entry.path)
    $link.TargetPath = $p.target
    $link.Arguments = $entry.arguments
    $link.WorkingDirectory = $p.working
    $link.IconLocation = $p.icon
    $link.Description = 'Review and apply Git patches'
    $link.Save()
}
"""
    payload = {
        "target": arguments[0],
        "working": str(working),
        "icon": f'"{icon}",0',
        "entries": [
            {
                "path": str(folder / "Patch to Repo.lnk"),
                "arguments": subprocess.list2cmdline(arguments[1:]),
            },
            {
                "path": str(folder / "Remove context menu.lnk"),
                "arguments": subprocess.list2cmdline([*arguments[1:], "--uninstall-menu"]),
            },
        ],
    }
    system = _environment_folder("SystemRoot", Path(r"C:\Windows"))
    powershell = system / "System32/WindowsPowerShell/v1.0/powershell.exe"
    if not powershell.is_file():
        raise OSError("Windows PowerShell was not found.")
    result = subprocess.run(
        [str(powershell), "-NoProfile", "-NonInteractive", "-Command", script],
        input=json.dumps(payload).encode("ascii"),
        capture_output=True,
        timeout=30,
        creationflags=subprocess.CREATE_NO_WINDOW,
        check=False,
    )
    if result.returncode:
        detail = result.stderr.decode("utf-8", "replace").strip().splitlines()
        raise OSError(detail[0] if detail else f"PowerShell exited with code {result.returncode}.")


def _remove_shortcuts() -> None:
    folder = shortcut_directory()
    for name in ("Patch to Repo.lnk", "Remove context menu.lnk"):
        (folder / name).unlink(missing_ok=True)
    if folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()
