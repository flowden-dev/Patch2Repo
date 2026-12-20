"""Per-user install and removal from a source checkout.

Run through Setup-Windows.cmd (install or update) or Uninstall-Windows.cmd.
"""

import argparse
import os
import shutil
import struct
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def data_directory() -> Path:
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData/Local")
    return Path(local) / "PatchToRepo"


def check_python() -> None:
    if (
        os.name != "nt"
        or not (3, 11) <= sys.version_info[:2] < (3, 14)
        or struct.calcsize("P") != 8
    ):
        raise SystemExit(
            "Windows and Python 3.11–3.13 x64 are required. Python 3.12 x64 is recommended."
        )
    if "WindowsApps" in sys.executable or "PythonSoftwareFoundation" in sys.base_prefix:
        raise SystemExit(
            "This is the Microsoft Store Python. It keeps new files in a private folder that "
            "Explorer cannot start. Install Python from python.org and run setup again."
        )


def runtime_works(python: Path) -> bool:
    if not python.is_file():
        return False
    try:
        result = subprocess.run(
            [str(python), "-c", "import sys; print(sys.version_info[:2])"],
            capture_output=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and result.stdout.strip() == str(sys.version_info[:2]).encode()


def remove_tree(folder: Path) -> bool:
    """Delete a folder unless a running program still uses files inside it."""
    if not folder.exists():
        return True
    staging = folder.with_name(folder.name + ".removing")
    shutil.rmtree(staging, ignore_errors=True)
    try:
        folder.rename(staging)
    except OSError:
        return False
    shutil.rmtree(staging, ignore_errors=True)
    return True


def install() -> int:
    runtime = data_directory() / "runtime"
    python = runtime / "Scripts/python.exe"
    if not runtime_works(python):
        if runtime.exists() and not remove_tree(runtime):
            raise SystemExit("Close Patch to Repo, then run setup again.")
        print("Creating a private Python environment...")
        venv.EnvBuilder(with_pip=True).create(runtime)
    print("Installing Patch to Repo and its dependencies...")
    result = subprocess.run([str(python), "-m", "pip", "install", "--upgrade", str(ROOT)])
    if result.returncode:
        raise SystemExit(
            "Installation failed. Close Patch to Repo if it is open, check the internet "
            "connection, and run setup again."
        )
    subprocess.run([str(python), "-m", "patchtorepo", "--install-menu"], check=True)
    subprocess.Popen([str(runtime / "Scripts/pythonw.exe"), "-m", "patchtorepo"])
    print("Installed. Right-click a .patch file and choose Review and apply patch.")
    print("On Windows 11 the command is under Show more options.")
    return 0


def uninstall(purge: bool) -> int:
    sys.path.insert(0, str(ROOT / "src"))
    from patchtorepo.integration import uninstall_menu

    folder = data_directory()
    staged = []
    for name in ("runtime", "applications"):
        source = folder / name
        if not source.exists():
            continue
        target = folder / f".{name}.removing"
        shutil.rmtree(target, ignore_errors=True)
        try:
            source.rename(target)
        except OSError as exc:
            for original, moved in staged:
                moved.rename(original)
            raise SystemExit(
                "Patch to Repo is still running. Close it and run this again."
            ) from exc
        staged.append((source, target))
    uninstall_menu()
    for _original, moved in staged:
        shutil.rmtree(moved, ignore_errors=True)
    print("Removed the Explorer menu, Start menu shortcuts and installed program files.")
    if not purge and sys.stdin.isatty():
        answer = input("Also delete settings and recovery copies? [y/N] ").strip().lower()
        purge = answer in ("y", "yes")
    if purge:
        if not remove_tree(folder):
            raise SystemExit(f"Could not delete {folder}. Close programs using it and retry.")
        print(f"Deleted {folder}.")
    elif folder.exists():
        print(f"Kept settings and recovery copies in {folder}.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--uninstall", action="store_true", help="remove the installation")
    parser.add_argument("--purge", action="store_true", help="also delete settings and backups")
    args = parser.parse_args()
    check_python()
    return uninstall(args.purge) if args.uninstall else install()


if __name__ == "__main__":
    raise SystemExit(main())
