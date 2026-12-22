"""Build an onedir application and release ZIP on the current operating system."""

import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tomllib
from importlib.metadata import distribution
from pathlib import Path


def main():
    root = Path(__file__).resolve().parents[1]
    version = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "version"
    ]
    command = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--windowed",
        "--onedir",
        "--name",
        "Patch2Repo",
        "--paths",
        str(root / "src"),
        "--collect-all",
        "pygments",
        "--collect-data",
        "patch2repo",
        "--add-data",
        f"{root / 'src/patch2repo/resources'}{os.pathsep}patch2repo/resources",
        "--icon",
        str(root / "src/patch2repo/resources/app.ico"),
        str(root / "scripts/entrypoint.py"),
    ]
    subprocess.run(command, cwd=root, check=True)
    folder = root / "dist/Patch2Repo"
    for name in ("LICENSE", "README.md", "THIRD_PARTY_NOTICES.md"):
        shutil.copy2(root / name, folder / name)
    shutil.copytree(root / "licenses", folder / "licenses", dirs_exist_ok=True)
    for package in (
        "pygments",
        "markdown-it-py",
        "mdurl",
        "pyinstaller",
        "shiboken6",
        "PySide6-Essentials",
    ):
        metadata = distribution(package)
        for file in metadata.files or []:
            if any(s in str(file).lower() for s in ("/licenses/", "/copying", "/license")):
                source = Path(metadata.locate_file(file))
                if source.is_file():
                    destination = folder / "licenses" / package / file.name
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, destination)
    executable = folder / ("Patch2Repo.exe" if os.name == "nt" else "Patch2Repo")
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    subprocess.run([str(executable), "--smoke-test"], env=env, cwd=folder, check=True, timeout=30)
    name = f"Patch2Repo-{version}-{platform.system().lower()}-{platform.machine().lower()}"
    archive = Path(
        shutil.make_archive(str(root / "dist" / name), "zip", root / "dist", "Patch2Repo")
    )
    with archive.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    archive.with_suffix(".zip.sha256").write_text(f"{digest}  {archive.name}\n", encoding="utf-8")
    print(f"Built and smoke-tested {archive}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
