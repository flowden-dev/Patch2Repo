# Development and packaging

Use Python 3.12 x64 and Git. Python 3.11–3.13 are covered by the CI configuration.
Runtime dependencies are Qt for Python Essentials 6.8.3, Pygments 2.21.0 and
markdown-it-py 4.4.0.
Dependencies are pinned in `pyproject.toml`; no web service is used at runtime.

```sh
python -m venv .venv
# Windows: .venv\Scripts\activate
# Linux:   source .venv/bin/activate
python -m pip install -e '.[dev,packaging]'
python -m patch2repo
```

The normal no-argument launch opens the UI; it does not install a menu or modify
any repository. Paths on the command line open as tabs; they may be patches, ZIP
bundles or folders. Use an isolated settings directory for development:

```powershell
$env:PATCH2REPO_DATA = "$env:TEMP\patch2repo-development"
python -m patch2repo "C:\Downloads\example.patch" "C:\Downloads\bundle.zip"
```

`PATCHTOREPO_DATA` from older versions is still honored.

`--smoke-test` creates a disposable repository, loads a sample patch, renders a
real code comparison and exits. It bypasses normal preferences, legacy import,
Explorer integration and the single-instance server.

## Checks

```sh
python -m ruff check .
python -m ruff format --check .
python -m pytest -q
python -m build
python -m patch2repo --smoke-test
```

Set `QT_QPA_PLATFORM=offscreen` on a headless host. Tests use actual Git processes
and isolated temporary repositories. Windows boundary tests create unique test
registry paths and temporary Start menu shortcut locations, never production
keys or shortcuts. The single-instance process test is skipped only when a
host's sandbox forbids Unix-domain sockets.

`python scripts/demo.py` renders the documentation images in `docs/images` at 2x scale from
synthetic disposable repositories. It never opens a real repository. The images show
the actual Qt application; the displayed `C:\dev\…` paths are demonstration labels.

`python scripts/render_icons.py` rebuilds `app.ico` and `app.png` from `app.svg`
(48 px and up) and `app-small.svg` (16 to 32 px). The UI icons are SVG paths in
`icons.py`, tinted per state at paint time. The bundled fonts are Inter for the
interface and JetBrains Mono NL for code; the NL variant has no ligatures, so `!=`,
`->` and `==` stay visible exactly as written.

## Build a desktop application

On Windows, **Build-Windows.cmd** creates an isolated build environment and runs
the packaging script. Alternatively:

```sh
python -m pip install '.[packaging]'
python scripts/build.py
```

PyInstaller creates `dist/Patch2Repo/`, smoke-tests the executable, and produces
a ZIP plus SHA-256 file. Build on the target OS; this is not a cross-compiler.
Keep the EXE and `_internal` directory together. The Windows bundle retains
replaceable Qt libraries; it does not use a one-file/self-extracting distribution.
Git remains an external dependency.

Build artifacts include the project license, third-party notices, GNU license
texts and discovered dependency license files. Before distributing a binary,
complete the Qt/PySide corresponding-source and licensing steps documented in
[third-party notices](../THIRD_PARTY_NOTICES.md).

CI uses read-only repository permissions and immutable action commit pins. It
runs the test matrix first, then uploads a Windows build artifact. Publishing a
release is a separate maintainer action. No tokens, repository URLs or accounts
are required for the application itself.

## Manual Windows acceptance

Before announcing a Windows release, check on Windows 10 x64:

1. Install with a normal user account; launch from Explorer and the Start menu; check the dark title bar and taskbar icon
2. Open `.patch`, `.diff` and a Git-format `.mpatch` in paths with spaces/non-ASCII text
3. Import AutoIt history and use both a unique match and multiple matching clones
4. Review text, binary, add/delete/rename changes; test 100%, 150% and 200% DPI
5. Apply to a disposable repository and verify unchanged index/history
6. Modify a reviewed file externally, then confirm Apply refuses the stale review
7. Open another patch while busy; confirm it opens in a new tab without replacing the active one.
   Select three numbered patches in Explorer and open them together; confirm the tabs are in order.
   Right-click a [code-patcher](https://github.com/flowden-dev/skills/blob/main/docs/code-patcher.md) ZIP
   and a folder of patches; confirm one tab per patch
8. Reinstall from a different folder; move the downloaded source and verify the menu still works
9. Remove integration; check default associations, unrelated shortcuts and repositories remain intact
10. Build and smoke-test the EXE; open it interactively and inspect syntax highlighting
11. Review a repository inside a OneDrive folder; confirm ordinary files are not reported as links
12. On a machine with only Visual Studio's Git, confirm Git is found and About shows its version
13. Open in editor with Auto, Visual Studio, VS Code and Notepad++ (installer, portable copy chosen
    with Browse); run `Uninstall-Windows.cmd` with the app open and closed
14. Confirm the Explorer entry reads Open with Patch2Repo on patch files, ZIP archives and folders;
    toggle each entry in Settings and check Explorer after each save
15. Update over a Patch to Repo 1.1 installation; confirm saved repositories and recovery copies
    moved, the old menu entry is gone and only one menu entry is shown
16. Commit and push to a GitHub repository through Git Credential Manager, once signed in and
    once signed out; push a branch without upstream and confirm the message

Linux engine/UI checks do not prove Explorer, PowerShell shortcut creation,
Windows file locking, Windows filesystem semantics or DPI behavior. The tests for
`visualstudio.py` use a stand-in for the Windows calls and do not prove that a real
Visual Studio jumps to the line.

### Scrolling and rapid application acceptance

On Windows, compare long lines and scroll each horizontal scrollbar while the
window stays focused: both text panes must move immediately. Repeat vertically
and with unequal line lengths. At 100%, 125% and 150% scaling, confirm that the
footer remains readable and review confirmation is next to Apply.

Click Next change repeatedly without moving the mouse: the button must stay in place while
its label changes. Turn on all four switches in Settings, review a disposable patch and
confirm that nothing is written before the main button is clicked.

Open a patch with a README that has images, tables and badges. Compare the formatted view at
100% and 150% scaling, switch to Raw text and back in the middle of the review, then edit the
file and confirm the preview follows the cursor.

Open a ZIP with patches for two repositories and click the main button in each tab. Both
must be committed and pushed. Repeat with the commit switch off, close the window after the
apply, open the ZIP again and finish with Commit all.

Open a ZIP with three patches for one repository. Click the main button in each tab without
waiting, with the repository open in Visual Studio. All three must be committed in order.

Close a tab and then the window while a large ZIP is loading and while repositories are
scanned. Both must close at once, and no `git.exe` may stay in Task Manager.

Tick one repository in Settings, Repositories and apply a ZIP that also has a patch for
another one, with all four switches on. The ticked one must only be applied. Commit and push
it in Visual Studio; its tab must then close by itself.

Apply patches for two repositories, commit one in Visual Studio and one in GitHub Desktop.
Both tabs must offer Push without a click, and Push all must push both. Push one from GitHub
Desktop and confirm that its tab closes when the switch for closing tabs is on.

Let a second clone push a commit, then open a patch. The button must say Update 1. Open one that
only fits the newer version, on a slow connection: the circle at the bottom right must turn until the
result is there. Try all
three answers of the question, and Update with a file open in Visual Studio that the update
changes. Lock such a file with another program and confirm that nothing stays half updated.
Disconnect the network and confirm that Apply asks instead of failing. Sign out of Git
Credential Manager and click Not checked: its window must appear, but not when a patch opens.

While a patch is applied, committed and pushed, go to the tab of another repository, step through its changes,
scroll and apply it. Nothing may stutter, and it must not wait for the push. Task Manager shows one or two more
processes of the app; they must be gone after the window is closed or ended in Task Manager.

Open the history with several hundred recovery copies in the data folder: the window must appear at once.

Push to a real remote and watch the bar at the bottom and the main button: both must keep
moving until the push is done. Try to close the window during the push.

Toggle the switch for closing tabs, restart and confirm it is remembered. The tab must close
only after the push, or after the commit on a branch without an upstream. An applied patch
without a commit and a failed check, apply, commit or push must remain visible. The window closes only
when the last tab closes this way.

### Code tools, undo and Visual Studio

Open a repository's solution in Visual Studio 2022 and a second, unrelated solution in another
instance. In Patch2Repo, go to a change far down in a file and press Ctrl+E. The file must open at
that line in the first instance, and its window must come to the front. Repeat with a dialog
open in Visual Studio, with no instance running, and with a file that is already open. If Visual Studio
runs as administrator and Patch2Repo does not, the file still opens, but the line may be lost.

At 100%, 150% and 200% scaling and on a second screen, hover names near all edges of the window: the
card must stay inside it and never cover the name. Open declarations and references with Ctrl+click, the
right mouse button, F12 and Shift+F12. Move the window by its title and resize it at every edge and corner.
Close it, restart the app and confirm that it comes back at the same place, also on the second screen.
Unplug that screen: the window must open on the first one. Go back and forward with the arrows, Alt+Left
and Alt+Right, and the side buttons of the mouse. Esc must close it and return to the same place.

Apply a patch, then click Undo apply with one of its files open in Visual Studio. Repeat with the
file locked by another program: nothing may change. Undo from the history after closing the patch.

In a repository set to Only apply, press Alt+Enter on the main keyboard and on the keypad. Open a
report with a required to-do and confirm that the list opens after the push and that Close
is beside the main button.

### Change overview acceptance

Compare a long file with changes near the beginning, middle and end. Both scrollbars
must show red/green locations even when those changes are outside the visible
text. Click each marker from either pane; verify both panes jump, retain their
horizontal positions and still repaint when scrolled. Drag the thumb by its
clear left edge; grabbing it must not jump first. Click a marker that overlaps
the thumb, then drag the blank track. Use the mouse wheel over both the code and
scrollbar, and test Up/Down/Home/End with the scrollbar focused. Check the toolbar's
change position and −/+ badges for a −7/+80 replacement, insertion, deletion and
binary file. Compare short lines on one side with long lines on the other and
verify matching viewport heights and vertical positions at the end of the file.
Switch files and resize the window to confirm markers never remain stale.
