<p align="center">
  <img src="src/patchtorepo/resources/app.png" width="96" alt="Patch to Repo icon">
</p>

<h1 align="center">Patch to Repo</h1>

<p align="center">
  Review a Git patch against your real working files, then apply it.<br>
  Nothing is staged, committed or reset.
</p>

<p align="center">
  <a href="https://github.com/flowden-dev/PatchToRepo/actions/workflows/ci.yml"><img src="https://github.com/flowden-dev/PatchToRepo/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-0b1019" alt="Windows 10 and 11">
  <img src="https://img.shields.io/badge/Python-3.11%20%E2%80%93%203.13-0b1019?logo=python&logoColor=white" alt="Python 3.11 to 3.13">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-0b1019" alt="MIT license"></a>
</p>

![Reviewing a C++ change side by side](docs/images/review.png)

Patch to Repo is a desktop reviewer for `.patch` files. Right-click a patch in Explorer and it finds the repository the patch belongs to, shows the before and after of every file, and applies the change to your working tree once you have checked it.

## Features

- Finds the target repository itself. Every saved repository is tested with `git apply --check`, and the one the patch fits is selected.
- Side-by-side diffs with syntax highlighting, character-level changes and a change map in each scrollbar.
- F8 steps through every change in every file. Files tick themselves off as you review them.
- Reads the notes that come with a patch: summary, to-do list and commit message from a `__README.html` delivery report, or the message of a `git format-patch` email.
- Copies the commit message to the clipboard when the patch is applied.
- Applies only what you reviewed. Git checks the patch again, a recovery copy is saved first, and the result is verified byte for byte.
- Opens files in Visual Studio, VS Code or Notepad++, and queues patches that arrive while you are reviewing.

## Install

You need Windows 10 (1809 or later) or Windows 11, [Python 3.11–3.13 x64](https://www.python.org/downloads/windows/) and Git. Git for Windows works, and so does the Git that ships with Visual Studio.

1. Download or clone this repository.
2. Run `Setup-Windows.cmd`.

Setup installs into your user profile without administrator rights, adds **Review and apply patch** to the Explorer menu of `.patch`, `.diff` and `.mpatch` files, and starts the app. On Windows 11 the command is under **Show more options**. Your default program for these files stays as it is.

Run `Setup-Windows.cmd` again to update. `Uninstall-Windows.cmd` removes everything and asks before deleting settings and recovery copies. To remove only the context menu, use **Settings → Remove menu**.

For a standalone build that needs no Python, run `Build-Windows.cmd` or download the Windows artifact of the latest [CI run](https://github.com/flowden-dev/PatchToRepo/actions/workflows/ci.yml).

## Review a patch

![Notes from the delivery report next to the patch](docs/images/notes.png)

1. Right-click the patch and choose **Review and apply patch**.
2. Press <kbd>F8</kbd> to step through the changes. The file list shows what you have reviewed.
3. Read the **Notes** tab if the patch came with a report.
4. Press <kbd>Alt</kbd>+<kbd>R</kbd> to confirm the review, then <kbd>Ctrl</kbd>+<kbd>Enter</kbd> to apply.
5. Commit with your usual Git client. The commit message is already on the clipboard.

| Key | Action |
| --- | --- |
| <kbd>F8</kbd> / <kbd>Shift</kbd>+<kbd>F8</kbd> | Next or previous change, across files |
| <kbd>Alt</kbd>+<kbd>↓</kbd> / <kbd>Alt</kbd>+<kbd>↑</kbd> | Next or previous file |
| <kbd>Ctrl</kbd>+<kbd>Space</kbd> | Mark the file reviewed |
| <kbd>Ctrl</kbd>+<kbd>E</kbd> | Open the file in your editor |
| <kbd>Alt</kbd>+<kbd>W</kbd> | Show spaces and tabs |
| <kbd>F1</kbd> | All shortcuts |

The [user guide](docs/user-guide.md) covers drafts, the patch queue, recovery copies and settings.

## Safety

![All files reviewed and ready to apply](docs/images/ready.png)

Patch to Repo never stages, commits, resets, stashes or pushes. A patch is applied completely or not at all, with no fuzzy matching or whitespace repair. Before writing, it repeats the Git checks, compares every affected file with the reviewed snapshot and saves the original files to a recovery ZIP. Unsafe paths, symlinks, submodules and external Git filters such as LFS are refused.

A successful check means the patch fits your files. Build and test the result as usual. The [safety notes](docs/safety.md) list supported inputs and limits.

## Development

```sh
python -m pip install -e ".[dev]"
python -m ruff check .
python -m ruff format --check .
python -m pytest -q
python -m patchtorepo --smoke-test
```

Tests run against real, disposable Git repositories. On a headless machine set `QT_QPA_PLATFORM=offscreen`. See [development](docs/development.md) and [architecture](docs/architecture.md).

## License

[MIT](LICENSE). The bundled Inter and JetBrains Mono fonts use the SIL Open Font License. Other components are listed in the [third-party notices](THIRD_PARTY_NOTICES.md).
