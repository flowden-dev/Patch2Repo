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

CLASSES = r"Software\Classes"
VERB_NAME = "Patch2Repo"
LEGACY_VERB_NAME = "PatchToRepo"
PATCH_EXTENSIONS = (".patch", ".diff", ".mpatch")
EXTENSIONS = PATCH_EXTENSIONS
KINDS = ("files", "archives", "folders")
KIND_LABELS = {
    "files": "Patch files (.patch, .diff, .mpatch)",
    "archives": "ZIP archives",
    "folders": "Folders, and the empty space inside a folder",
}
MENU_TEXT = {
    "files": "Review with Patch2Repo",
    "archives": "Review patches with Patch2Repo",
    "folders": "Review patches with Patch2Repo",
}
SHORTCUT_FOLDER = "Patch2Repo"
LEGACY_SHORTCUT_FOLDER = "Patch to Repo"


@dataclass(frozen=True)
class Installed:
    target: Path
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class Verb:
    kind: str
    key: str
    placeholder: str = "%1"


def verbs(kind: str, name: str = VERB_NAME) -> tuple[Verb, ...]:
    association = CLASSES + r"\SystemFileAssociations\{}\shell\{}"
    if kind == "files":
        return tuple(Verb(kind, association.format(ext, name)) for ext in PATCH_EXTENSIONS)
    if kind == "archives":
        return (Verb(kind, association.format(".zip", name)),)
    if kind == "folders":
        return (
            Verb(kind, CLASSES + rf"\Directory\shell\{name}"),
            Verb(kind, CLASSES + rf"\Directory\Background\shell\{name}", "%V"),
        )
    raise ValueError(f"Unknown menu kind: {kind}")


def all_verbs() -> tuple[Verb, ...]:
    return tuple(verb for kind in KINDS for verb in verbs(kind))


def legacy_verbs() -> tuple[Verb, ...]:
    return tuple(
        Verb("files", CLASSES + rf"\SystemFileAssociations\{ext}\shell\{LEGACY_VERB_NAME}")
        for ext in PATCH_EXTENSIONS
    )


def normalize_kinds(kinds) -> tuple[str, ...]:
    chosen = set(kinds or ())
    return tuple(kind for kind in KINDS if kind in chosen)


def launch_command(arguments: list[str], placeholder: str = "%1") -> str:
    # the placeholder is always quoted; list2cmdline alone would leave it bare
    if any("\x00" in arg or '"' in arg for arg in arguments):
        raise ValueError("Invalid launch path.")
    return subprocess.list2cmdline(arguments) + f' -- "{placeholder}"'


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


def _read(key_path: str, value: str = "") -> str | None:
    if os.name != "nt":
        return None
    import winreg

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY
        ) as key:
            data, _ = winreg.QueryValueEx(key, value)
            return data if isinstance(data, str) else None
    except OSError:
        return None


def registered_command(extension: str = ".patch") -> str | None:
    return _read(verbs("files")[PATCH_EXTENSIONS.index(extension)].key + r"\command")


def registered_commands() -> dict[str, str]:
    """Registered command per verb key, for every kind this app owns."""
    found = {}
    for verb in all_verbs():
        command = _read(verb.key + r"\command")
        if command:
            found[verb.key] = command
    return found


def _working(command: str) -> bool:
    try:
        return all(Path(p).is_file() for p in command_paths(command))
    except ValueError:
        return False


def installed_kinds() -> tuple[str, ...]:
    """Kinds whose verbs are all registered."""
    commands = registered_commands()
    return tuple(kind for kind in KINDS if all(verb.key in commands for verb in verbs(kind)))


def menu_state() -> tuple[str, str]:
    """(state, sentence) for the Settings dialog."""
    if os.name != "nt":
        return "unsupported", "The Explorer context menu is available on Windows only."
    commands = registered_commands()
    if not commands:
        return "absent", (
            "Not installed. Choose what the menu should appear on, then Install. "
            "Your default programs stay unchanged."
        )
    broken = [c for c in commands.values() if not _working(c)]
    if broken:
        try:
            missing = next(p for p in command_paths(broken[0]) if not Path(p).is_file())
        except (ValueError, StopIteration):
            missing = broken[0]
        return "broken", (
            f"Installed, but the program it starts is missing: {missing}. "
            "Choose Install / repair to fix it."
        )
    return "installed", (
        "Installed for your Windows account. On Windows 11 it is under Show more options."
    )


def _delete_tree(key_path: str, errors: list[str]) -> None:
    import winreg

    for key in (key_path + r"\command", key_path):
        try:
            winreg.DeleteKeyEx(winreg.HKEY_CURRENT_USER, key, winreg.KEY_WOW64_64KEY, 0)
        except FileNotFoundError:
            pass
        except OSError as exc:
            errors.append(str(exc))


def _write(verb: Verb, arguments: list[str], icon: str) -> None:
    import winreg

    flags = winreg.KEY_WRITE | winreg.KEY_WOW64_64KEY
    command = launch_command(arguments, verb.placeholder)
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, verb.key, 0, flags) as key:
        winreg.SetValueEx(key, "MUIVerb", 0, winreg.REG_SZ, MENU_TEXT[verb.kind])
        winreg.SetValueEx(key, "Icon", 0, winreg.REG_SZ, icon)
        # one process per selected item; they hand their paths to the open window
        winreg.SetValueEx(key, "MultiSelectModel", 0, winreg.REG_SZ, "Document")
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, verb.key + r"\command", 0, flags) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, command)


def _register(kinds, arguments: list[str], icon: str) -> list[str]:
    errors: list[str] = []
    chosen = normalize_kinds(kinds)
    for verb in legacy_verbs():
        _delete_tree(verb.key, errors)
    for kind in KINDS:
        for verb in verbs(kind):
            if kind in chosen:
                _write(verb, arguments, icon)
            else:
                _delete_tree(verb.key, errors)
    _notify_shell()
    return errors


def install_menu(data_dir: Path, kinds=KINDS) -> Installed:
    if os.name != "nt":
        raise OSError("Explorer integration is available on Windows only.")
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
                target / "patch2repo",
                ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
            )
            launcher = target / "launch.pyw"
            launcher.write_text(
                "from patch2repo.app import main\nraise SystemExit(main())\n", encoding="utf-8"
            )
            executable = Path(sys.executable).with_name("pythonw.exe")
            if not executable.is_file():
                raise OSError(
                    "pythonw.exe is missing. Install the standard Windows Python distribution."
                )
            arguments = [str(executable), str(launcher)]
            icon = target / "patch2repo/resources/app.ico"
        launch_command(arguments)
    except (OSError, ValueError):
        shutil.rmtree(target, ignore_errors=True)
        raise
    errors = _register(kinds, arguments, f'"{icon}",0')
    warnings = (
        [f"Some old menu entries could not be removed: {'; '.join(errors)}"] if errors else []
    )
    try:
        _install_shortcuts(arguments, icon, target)
    except (OSError, subprocess.SubprocessError) as exc:
        warnings.append(f"Start menu shortcuts could not be created: {exc}")
    return Installed(target, tuple(warnings))


def update_menu(data_dir: Path, kinds) -> Installed | None:
    """Change which kinds show the menu, reusing the installed copy when it still works."""
    if os.name != "nt":
        raise OSError("Explorer integration is available on Windows only.")
    chosen = normalize_kinds(kinds)
    if not chosen:
        uninstall_menu()
        return None
    commands = [c for c in registered_commands().values() if _working(c)]
    if not commands:
        return install_menu(data_dir, chosen)
    arguments = command_paths(commands[0])
    icon_key = next(v.key for v in all_verbs() if v.key in registered_commands())
    icon = _read(icon_key, "Icon") or f'"{arguments[0]}",0'
    errors = _register(chosen, arguments, icon)
    if errors:
        raise OSError("Some menu entries could not be changed: " + "; ".join(errors))
    return None


def prune_installations(
    data_dir: Path, keep: set[Path] = frozenset(), min_age: float = 600
) -> list[Path]:
    """Delete older application copies. Call only while holding the single-instance lock."""
    folder = data_dir / "applications"
    if not folder.is_dir():
        return []
    commands = list(registered_commands().values()) if os.name == "nt" else []
    if os.name == "nt":
        commands += [c for c in (_read(v.key + r"\command") for v in legacy_verbs()) if c]
    commands += [c for c in (registered_command(e) for e in PATCH_EXTENSIONS) if c]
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
    errors: list[str] = []
    for verb in (*all_verbs(), *legacy_verbs()):
        _delete_tree(verb.key, errors)
    _notify_shell()
    try:
        _remove_shortcuts()
    except OSError as exc:
        errors.append(str(exc))
    if errors:
        raise OSError("Some menu entries could not be removed: " + "; ".join(errors))


def _programs_folder() -> Path:
    appdata = _environment_folder("APPDATA", Path.home() / "AppData/Roaming")
    return appdata / "Microsoft/Windows/Start Menu/Programs"


def shortcut_directory() -> Path:
    return _programs_folder() / SHORTCUT_FOLDER


def legacy_shortcut_directory() -> Path:
    return _programs_folder() / LEGACY_SHORTCUT_FOLDER


def _install_shortcuts(arguments: list[str], icon: Path, working: Path) -> None:
    import json

    _remove_legacy_shortcuts()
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
    $link.Description = 'Review, apply and commit Git patches'
    $link.Save()
}
"""
    payload = {
        "target": arguments[0],
        "working": str(working),
        "icon": f'"{icon}",0',
        "entries": [
            {
                "path": str(folder / "Patch2Repo.lnk"),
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


def _remove_folder(folder: Path, names: tuple[str, ...]) -> None:
    for name in names:
        (folder / name).unlink(missing_ok=True)
    if folder.is_dir() and not any(folder.iterdir()):
        folder.rmdir()


def _remove_legacy_shortcuts() -> None:
    _remove_folder(legacy_shortcut_directory(), ("Patch to Repo.lnk", "Remove context menu.lnk"))


def _remove_shortcuts() -> None:
    _remove_folder(shortcut_directory(), ("Patch2Repo.lnk", "Remove context menu.lnk"))
    _remove_legacy_shortcuts()
