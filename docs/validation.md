# Validation

This record describes local checks for version **1.10.1** on **2026-12-26**.
It does not represent a hosted CI run or native Windows acceptance.

| Check | Result |
| --- | --- |
| Environment | Python 3.13 and 3.11, Git 2.43.0, PySide6 6.8.3; Linux x86_64 |
| Regression suite | 822 passed; 2 skipped, on both Python versions |
| Random use of the window | 5,900 random clicks and keys on patches for two repositories, while files and commits changed outside and helper processes were ended: no error, no hang, no damaged repository |
| Longest pause of the window during apply, commit and push | 0.04 seconds |
| Apply, commit and push of 14 large files | 4 seconds |
| Second repository during a push of 4 seconds | Pushed after 1.4 seconds |
| History with 250 recovery copies to read in | Longest pause 0.03 seconds |
| Scopes and names | Compared with Python's `ast` and with Universal Ctags on wxWidgets: scopes 99.9% and 98.9% the same, declarations 99% for locals, members, variables and types |
| Name search in 10,146 files | Usually 0.1 to 0.4 seconds, 1.4 seconds for very common names |
| Broken source text | 158,000 random inputs: no crash, at most 1.4 seconds |
| Comment removal | 292 real files with added comments: code never changed, 284 files restored exactly, comments left in the other 8 |
| Markdown stress test | 82,000 random document pairs with 1.9.0: no crash, no lost line, no hidden change. 16,000 more give exactly the same result in both versions |
| Ruff lint and formatting | Passed |
| Source distribution and wheel | Built; fonts and icons included in the wheel |
| Application smoke test | Passed from source and from the installed wheel, with a helper process |
| PyInstaller onedir build | Built and smoke-tested on Linux. The helper process ends when the app is killed |
| Documentation images | Rendered by `scripts/demo.py` from the actual Qt application |

The pauses were measured on two processor cores with every Git command slowed down by 0.06 seconds, about
what starting a program costs on Windows.

The skipped cases need the native Windows registry, Start menu shortcuts and
`CommandLineToArgvW`, so they only run on Windows.

The rows for the 14 large files, the second repository, the history with 250 recovery copies and the
PyInstaller build were measured with 1.10.0. The rows for scopes, name search, broken source text and
comment removal are from 1.9.0. That code only changed names, texts and buttons since.

The suite covers real Git application, index and history preservation, repository
scanning, local edits, stale reviews, unsafe paths, attributes and encodings, binary
patches, recovery failures, draft editing, scroll synchronization, change navigation
across files and patches, review progress, opt-in confirmation, the one-click apply,
commit and push run, formatted Markdown and its raw text switch, the status bar during a slow and a failed push,
a patch that does not fit while the server is still being asked, row order, button groups and tooltips,
patch tabs, ZIP bundles and folders, undo and its refusals, the history, declarations and references with their window,
the settings window, helper processes that end or never start, work in one repository during a push to another, review comments, comment removal, messages for an agent,
delivery report parsing and order, commits that leave other staged work alone,
commit plans with local edits, later edits and ignored files, hook rejections,
pushes to a local remote, batch apply and commit across repositories, rechecks of
other tabs, bundles that are applied, closed and committed later, several patches for one
repository without waiting, closing during reads, commits and pushes from other programs, update
checks and fast-forwards with a teammate, a refused, silent and missing server, updates that stop halfway, job coordination between tabs, settings migration from Patch to Repo,
editor detection, Git discovery, reparse point handling and old installation
cleanup.

The jump to a line in Visual Studio is tested against a stand-in for the Windows calls. The layout of
the COM structures was compared with the MinGW-w64 headers at compile time.

Windows executable, Explorer, Visual Studio, Notepad++, Git Credential Manager, DPI
and title bar behavior still require the
[manual Windows acceptance checks](development.md#manual-windows-acceptance).
