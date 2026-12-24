"""Shell-free Git execution with explicit environment and output limits."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import cancel
from .patch import PatchError

MAX_OUTPUT = 8 * 1024 * 1024


class GitError(PatchError):
    pass


@dataclass(frozen=True)
class Result:
    code: int
    stdout: bytes
    stderr: bytes

    @property
    def detail(self) -> str:
        return (self.stderr + self.stdout).decode("utf-8", "replace").strip()

    def require(self) -> Result:
        if self.code:
            raise GitError(self.detail or f"Git exited with code {self.code}.")
        return self


def environment(prompts: bool = False) -> dict[str, str]:
    """Clean Git environment. Prompts stay off except for push, where a credential
    helper may need to show its sign-in window."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1", LC_ALL="C", LANG="C")
    if not prompts:
        env["GIT_TERMINAL_PROMPT"] = "0"
    return env


def git_candidates(saved: str = "", env=None) -> list[str]:
    """Git for Windows locations, then PATH, then the copies bundled with other tools."""
    env = os.environ if env is None else env
    candidates = [saved] if saved else []
    exe = "git.exe" if os.name == "nt" else "git"
    if os.name == "nt":
        roots = [
            Path(env[k]) for k in ("ProgramW6432", "ProgramFiles", "LOCALAPPDATA") if env.get(k)
        ]
        for root in roots:
            for suffix in ("Git/cmd/git.exe", "Programs/Git/cmd/git.exe"):
                candidates.append(str(root / suffix))
    for directory in os.get_exec_path(env):
        if Path(directory).is_absolute():
            candidate = shutil.which(exe, path=directory)
            if candidate:
                candidates.append(candidate)
    if os.name == "nt":
        for root in roots:
            # Visual Studio and GitHub Desktop ship their own Git
            studio = root / "Microsoft Visual Studio"
            bundled = "Common7/IDE/CommonExtensions/Microsoft/TeamFoundation/Team Explorer/Git/cmd/git.exe"
            candidates.extend(str(p) for p in sorted(studio.glob(f"*/*/{bundled}"), reverse=True))
            desktop = root / "GitHubDesktop"
            candidates.extend(
                str(p)
                for p in sorted(desktop.glob("app-*/resources/app/git/cmd/git.exe"), reverse=True)
            )
    return candidates


def find_git(saved: str = "") -> str:
    for candidate in git_candidates(saved):
        path = Path(candidate)
        if path.is_absolute() and path.is_file():
            return str(path.resolve())
    raise GitError(
        "Git was not found. Install Git for Windows or choose its executable in Settings."
    )


class Git:
    def __init__(self, executable: str = ""):
        self.executable = find_git(executable)
        version = self.run(None, "--version").require().stdout
        if not version.startswith(b"git version "):
            raise GitError("The selected executable did not identify itself as Git.")

    def run(
        self,
        cwd: Path | None,
        *args: str,
        data: bytes | None = None,
        timeout: int = 45,
        max_output: int = MAX_OUTPUT,
        prompts: bool = False,
        extra_env: dict[str, str] | None = None,
    ) -> Result:
        command = [
            self.executable,
            "--no-pager",
            "-c",
            "core.quotePath=false",
            "-c",
            "core.fsmonitor=false",
            "-c",
            "apply.ignoreWhitespace=no",
            "-c",
            "apply.whitespace=warn",
            *args,
        ]
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        cancel.check()
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            try:
                with subprocess.Popen(
                    command,
                    cwd=cwd,
                    stdin=subprocess.PIPE if data is not None else None,
                    stdout=out,
                    stderr=err,
                    env={**environment(prompts), **(extra_env or {})},
                    creationflags=flags,
                ) as process:
                    try:
                        with cancel.watch(process):
                            process.communicate(data, timeout=timeout)
                    except BaseException:
                        process.kill()
                        raise
            except subprocess.TimeoutExpired as exc:
                raise GitError(
                    f"Git timed out after {timeout} seconds. If this happened during Apply, inspect "
                    "the recovery bundle and working files before retrying."
                ) from exc
            except OSError as exc:
                raise GitError(f"Git could not start: {exc}") from exc
            cancel.check()
            out.seek(0)
            err.seek(0)
            stdout, stderr = out.read(max_output + 1), err.read(MAX_OUTPUT + 1)
        if len(stdout) > max_output or len(stderr) > MAX_OUTPUT:
            raise GitError(
                f"Git output exceeded its limit ({max_output // (1024 * 1024)} MiB stdout / 8 MiB stderr); operation status needs inspection."
            )
        return Result(process.returncode, stdout, stderr)

    def apply(
        self,
        root: Path,
        data: bytes,
        *options: str,
        sandbox: bool = False,
        git_dir: Path | None = None,
        filters: tuple[str, ...] = (),
        attributes_file: Path | None = None,
    ) -> Result:
        settings = []
        for name in filters:
            # attribute checks refuse these drivers; also suppress execution during trial writes
            for key, value in (
                ("clean", ""),
                ("smudge", ""),
                ("process", ""),
                ("required", "false"),
            ):
                settings.extend(("-c", f"filter.{name}.{key}={value}"))
        if git_dir is not None:
            settings.extend((f"--git-dir={git_dir}", f"--work-tree={root}"))
        if attributes_file is not None:
            settings.extend(("-c", f"core.attributesFile={attributes_file}"))
        return self.run(
            root,
            *settings,
            "apply",
            "--whitespace=warn",
            "-p1",
            *(["--no-index"] if sandbox and git_dir is None else []),
            *options,
            "-",
            data=data,
            timeout=120 if "--check" not in options else 45,
        )
