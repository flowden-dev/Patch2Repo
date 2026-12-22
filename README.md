<p align="center">
  <img src="src/patch2repo/resources/app.png" width="96" alt="Patch2Repo icon">
</p>

<h1 align="center">Patch2Repo</h1>

<p align="center">
  Review Git patches against your real working files, apply them safely<br>
  and commit them, from one window.
</p>

<p align="center">
  <a href="https://github.com/flowden-dev/Patch2Repo/actions/workflows/ci.yml"><img src="https://github.com/flowden-dev/Patch2Repo/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-0b1019" alt="Windows 10 and 11">
  <img src="https://img.shields.io/badge/Python-3.11%20%E2%80%93%203.13-0b1019?logo=python&logoColor=white" alt="Python 3.11 to 3.13">
  <img src="https://img.shields.io/badge/Qt-PySide6%206.8-0b1019?logo=qt&logoColor=white" alt="Qt for Python 6.8">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-0b1019" alt="MIT license"></a>
</p>

![Two patches from one ZIP bundle, open in tabs](docs/images/review.png)

Patch2Repo is a desktop tool for patches you did not write yourself, from a colleague, a review bot or an AI assistant. Right-click a `.patch` file, a ZIP bundle or a folder in Explorer. Patch2Repo finds the repository each patch belongs to and shows the real before and after of every file. Once you have checked the changes, it applies exactly what you reviewed and commits it with the message that came with the patch.

## What it does

- Opens single patches, ZIP bundles with several patches, and folders. Each patch gets its own tab.
- Finds the target repository by itself: every saved repository is tested with `git apply --check`, four at a time.
- Shows side-by-side diffs with syntax highlighting, character-level changes and a change map in each scrollbar.
- <kbd>F8</kbd> steps through every change, across files and on into the next patch. Files tick themselves off as you go.
- Applies only what you reviewed. Git checks the patch again, a recovery ZIP is saved first and the result is verified byte for byte.
- Commits only the patch's files, with the message from the delivery report, and can push the branch afterwards.
- Applies or commits a whole bundle at once, across several repositories, in the order the report gives.
- Reads the notes that come with a patch: summary, to-do list and commit message from a `__README.html` report, or the message of a `git format-patch` email.
- Lets you edit the result of any file before applying. <kbd>F2</kbd> opens the editor and <kbd>Ctrl</kbd>+<kbd>S</kbd> writes your version back into the `.patch`, even inside a ZIP bundle.
- Opens files in Visual Studio, VS Code or Notepad++ at the current line.

## How a patch travels

```mermaid
flowchart LR
    open["Patch, ZIP<br>or folder"] --> find["Find the repository<br>git apply --check"]
    find --> preview["Preview in a<br>temporary work tree"]
    preview --> review["Review<br>F8, mark files"]
    review --> apply["Apply<br>recheck, recovery ZIP,<br>verify bytes"]
    apply --> commit["Commit<br>only the patch's files"]
    commit -.-> push["Push<br>(optional)"]
```

The preview runs Git in an isolated work tree that uses your repository's own attributes and configuration, so line endings and encodings in the preview match what Apply writes.

## Install

You need Windows 10 (1809 or later) or Windows 11, [Python 3.11–3.13 x64](https://www.python.org/downloads/windows/) and Git. Git for Windows works, and so does the Git that ships with Visual Studio or GitHub Desktop.

1. Download or clone this repository.
2. Run `Setup-Windows.cmd`.

Setup installs into your user profile without administrator rights and starts the app. It adds **Review with Patch2Repo** to the Explorer menu of patch files, ZIP archives and folders. You choose which of these get the menu entry in **Settings → System**. On Windows 11 the entry is under **Show more options**. Your default programs stay as they are.

Run `Setup-Windows.cmd` again to update. Settings from Patch to Repo 1.1 move over on the first start. `Uninstall-Windows.cmd` removes everything and asks before deleting settings and recovery copies.

For a standalone build that needs no Python, run `Build-Windows.cmd` or download the Windows artifact of the latest [CI run](https://github.com/flowden-dev/Patch2Repo/actions/workflows/ci.yml).

## Review, apply, commit

1. Right-click a patch, a ZIP bundle or a folder and choose **Review with Patch2Repo**.
2. Press <kbd>F8</kbd> to walk through the changes. The file list shows what you have reviewed.
3. Press <kbd>Alt</kbd>+<kbd>R</kbd> to confirm the review, then <kbd>Ctrl</kbd>+<kbd>Enter</kbd> to apply.
4. Press <kbd>Ctrl</kbd>+<kbd>Enter</kbd> again to commit. The message from the report is already filled in.

![The Commit tab after applying a patch](docs/images/commit.png)

The **Commit** tab shows the message, the branch and the files that go into the commit. Edit the message there if you like. Turn on **Commit after apply** in the menu next to the Apply button and one <kbd>Ctrl</kbd>+<kbd>Enter</kbd> applies and commits. **Push after commit** pushes the branch to its upstream as well.

| Key | Action |
| --- | --- |
| <kbd>F8</kbd> / <kbd>Shift</kbd>+<kbd>F8</kbd> | Next or previous change, across files and patches |
| <kbd>Alt</kbd>+<kbd>R</kbd> | Confirm the review |
| <kbd>F2</kbd> / <kbd>Ctrl</kbd>+<kbd>S</kbd> | Edit a file's result, save it into the patch |
| <kbd>Ctrl</kbd>+<kbd>Enter</kbd> | Next step for this patch: apply, commit, push |
| <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>Enter</kbd> | Apply or commit every patch that is ready |
| <kbd>Ctrl</kbd>+<kbd>Tab</kbd> | Next patch |
| <kbd>Ctrl</kbd>+<kbd>E</kbd> | Open the file in your editor |
| <kbd>F1</kbd> | All shortcuts |

## Bundles and several patches

![Two reviewed patches, ready for Apply all](docs/images/ready.png)

A ZIP bundle opens one tab per patch, in the order its `__README.html` lists them. Patches for the same repository are applied one after the other. When a patch needs an earlier one, it is checked again after each apply and becomes ready on its own.

**Apply all** applies every patch you have confirmed, in tab order, and stops at the first problem. **Commit all** then commits each applied patch with its own message, across all repositories. Another patch for the same repository keeps its review marks when its files did not change.

## Notes from the delivery report

![Notes from the delivery report next to the patch](docs/images/notes.png)

The **Notes** tab shows the report's title, what changed, the to-do list, open issues, checks and the commit message. Required to-do items put a count on the tab and are repeated after Apply and after the commit, so a database script or a rebuild is not forgotten.

## Safety

A patch is applied completely or not at all, with no fuzzy matching or whitespace repair. Before writing, Patch2Repo repeats the Git checks, compares every affected file with the reviewed snapshot and saves the originals to a recovery ZIP. Unsafe paths, symlinks, submodules and external Git filters such as LFS are refused.

A commit contains only the files of that patch. Other staged or unstaged work in the repository stays as it is. If a file already had local edits before the patch, or changed after Apply, Patch2Repo names it and asks before committing. It never resets, stashes, amends or force-pushes, and it only talks to a remote when you push.

A successful check means the patch fits your files. Build and test the result as usual. The [safety notes](docs/safety.md) list supported inputs and limits.

## Under the hood

Patch2Repo is about 9,400 lines of Python with a Qt Widgets interface, plus around 260 tests. The Git engine knows nothing about Qt and is tested on its own against real, throwaway repositories.

| Part | What it does |
| --- | --- |
| `engine.py` | Repository checks, the isolated preview, guarded apply, commit and push |
| `sources.py` | Reads patches from files, ZIP bundles and folders without extracting anything |
| `review.py` | One tab: repository choice, review progress, apply, commit and push |
| `window.py` | Tabs, batch apply and commit, and which background jobs may run together |
| `patch.py`, `binary.py` | Strict patch inventory and validation of Git binary payloads |
| `integration.py` | Per-user Explorer menu entries for patch files, ZIP archives and folders |

Some decisions worth a look:

- Git does the patching. The Python parser is an extra gate for paths and file inventory, never a second patch engine.
- Review and Apply compare immutable byte snapshots, the index, HEAD and the effective attributes. A changed file between review and Apply stops the write.
- Background jobs never block the window. Writes to a repository wait for other jobs on that repository, and stale results are dropped.
- The CI matrix runs the full suite on Linux and Windows with Python 3.11 to 3.13 and builds a Windows package.

[Architecture](docs/architecture.md) has the details.

## Development

```sh
python -m pip install -e ".[dev]"
python -m ruff check .
python -m ruff format --check .
python -m pytest -q
python -m patch2repo --smoke-test
```

Set `QT_QPA_PLATFORM=offscreen` on a headless machine. See [development](docs/development.md) and the [user guide](docs/user-guide.md).

## License

[MIT](LICENSE). The bundled Inter and JetBrains Mono fonts use the SIL Open Font License. Other components are listed in the [third-party notices](THIRD_PARTY_NOTICES.md).
