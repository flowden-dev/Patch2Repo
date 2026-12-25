<p align="center">
  <img src="src/patch2repo/resources/app.png" width="96" alt="Patch2Repo icon">
</p>

<h1 align="center">Patch2Repo</h1>

<p align="center">
  Review a Git patch, then apply, commit and push it with one click.
</p>

<p align="center">
  <a href="https://github.com/flowden-dev/Patch2Repo/actions/workflows/ci.yml"><img src="https://github.com/flowden-dev/Patch2Repo/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-0b1019" alt="Windows 10 and 11">
  <img src="https://img.shields.io/badge/Python-3.11%20to%203.13-0b1019?logo=python&logoColor=white" alt="Python 3.11 to 3.13">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-0b1019" alt="MIT license"></a>
</p>

![A patch open in Patch2Repo, with the current file on the left and the result on the right](docs/images/review.png)

Patch2Repo is a Windows app for working with `.patch` files. Open one from Explorer and it finds the repository the patch belongs to, shows every file before and after, and applies the change once you approve it. A ZIP with several patches opens as tabs, even when they belong to different repositories.

## Features

- Finds the right repository by testing the patch against all the ones you saved
- Shows a side-by-side diff with syntax highlighting and a map of all changes in the scrollbar
- Shows Markdown files formatted, changes included, with a button for the raw text
- Walks through every change, file and patch with a single button or <kbd>F8</kbd>
- Explains the code while you review: hover a name for its declaration and comment, <kbd>Ctrl</kbd>+click to open it, and find every reference in the repository, including the places the patch does not touch
- Collects your review comments and copies them as one message for the author of the patch
- Takes out the code comments a patch adds, in one file or everywhere, without changing code
- Applies, commits and pushes in one click, or step by step if you prefer
- Puts the files back with one click while nothing was changed or committed since the apply
- Notices when teammates pushed new commits and offers to update before it applies
- Takes the commit message and to-do list from the report in a [code-patcher](#use-it-with-an-ai-agent) ZIP
- Lets you correct a file before applying and saves your edit back into the patch
- Copies a ready message for Claude or another agent when a patch does not fit or a build fails
- Keeps a searchable history of applied patches with their commits
- Opens files in Visual Studio, VS Code or Notepad++ at the line you are looking at

![References of a function. An amber ring marks a place the patch does not change](docs/images/references.png)

## Get started

You need Windows 10 or 11, [Python 3.11 to 3.13 (x64)](https://www.python.org/downloads/windows/) and Git.

1. Download or clone this repository and run `Setup-Windows.cmd`. It needs no administrator rights.
2. Click **Add** and choose a repository. You do this once per repository.
3. Right-click a patch, ZIP or folder in Explorer and choose **Open with Patch2Repo**. On Windows 11 the entry is under **Show more options**.

The [getting started guide](docs/getting-started.md) shows the one-click setup and how to review a patch with the mouse or the keyboard.

To run it without Python, build a standalone version with `Build-Windows.cmd`.

## Use it with an AI agent

[code-patcher](https://github.com/flowden-dev/skills/blob/main/docs/code-patcher.md) is a skill for Claude, Codex and other coding agents. The agent works in a copy of your repository and gives you a ZIP with the patches, commit messages and a to-do list. Right-click the ZIP and choose **Open with Patch2Repo**.

You can install the skill from the [skills repository](https://github.com/flowden-dev/skills#install). It is optional: Patch2Repo also opens patches from `git diff` and `git format-patch`.

## What happens when you click Apply

1. Patch2Repo asks the server for new commits. If there are any, you decide whether to update first. You can switch this off per repository.
2. It checks the patch and your files again. If anything changed since your review, it stops.
3. It saves the original files to a recovery ZIP.
4. Git applies the whole patch or nothing, and the result is compared byte for byte with the preview.

A commit contains only the files of that patch, so your other work stays as it is. Committing and pushing automatically are off until you turn them on, and a push is never forced. The [safety notes](docs/safety.md) list everything that is checked and which patches are refused.

## How it is built

The app is written in Python with Qt (PySide6). Its Git engine contains no interface code and is tested against real, temporary repositories.

- Git does all the patching. A separate parser checks paths and the file list before anything is written.
- The preview is built in a temporary folder with the repository's own line ending and encoding settings, so it matches what Apply writes.
- Git runs in the background, several commands at a time, and large files are compared in helper processes, so the window stays responsive. Jobs that write to the same repository wait for each other.
- CI runs the tests on Windows and Linux with Python 3.11, 3.12 and 3.13.

The [architecture](docs/architecture.md) explains these parts in detail.

## Development

```sh
python -m pip install -e ".[dev]"
python -m pytest -q
python -m patch2repo
```

[Development](docs/development.md) covers checks, packaging and screenshots. The [user guide](docs/user-guide.md) describes every feature, and [CONTRIBUTING.md](CONTRIBUTING.md) is the place to start for a pull request.

## License

[MIT](LICENSE). Fonts and libraries are listed in the [third-party notices](THIRD_PARTY_NOTICES.md).
