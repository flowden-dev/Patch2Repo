# Validation

This record describes local checks for version **1.8.0** on **2026-12-25**.
It does not represent a hosted CI run or native Windows acceptance.

| Check | Result |
| --- | --- |
| Environment | Python 3.13, Git 2.43.0, PySide6 6.8.3; Linux x86_64 |
| Regression suite | 486 passed; 2 skipped |
| Markdown stress test | 82,000 random document pairs: no crash, no lost line, no hidden change |
| Ruff lint and formatting | Passed |
| Source distribution and wheel | Built; fonts and icons included in the wheel |
| Application smoke test | Passed from source and from the installed wheel |
| PyInstaller onedir build | Built and smoke-tested on Linux |
| Documentation images | Rendered by `scripts/demo.py` from the actual Qt application |

The skipped cases need the native Windows registry, Start menu shortcuts and
`CommandLineToArgvW`. They run in the Windows CI jobs.

The suite covers real Git application, index and history preservation, repository
scanning, local edits, stale reviews, unsafe paths, attributes and encodings, binary
patches, recovery failures, draft editing, scroll synchronization, change navigation
across files and patches, review progress, opt-in confirmation, the one-click apply,
commit and push run, formatted Markdown and its raw text switch, the status bar during a slow and a failed push,
patch tabs, ZIP bundles and folders,
delivery report parsing and order, commits that leave other staged work alone,
commit plans with local edits, later edits and ignored files, hook rejections,
pushes to a local remote, batch apply and commit across repositories, rechecks of
other tabs, bundles that are applied, closed and committed later, several patches for one
repository without waiting, closing during reads, commits and pushes from other programs, update
checks and fast-forwards with a teammate, a refused, silent and missing server, updates that stop halfway, job coordination between tabs, settings migration from Patch to Repo,
editor detection, Git discovery, reparse point handling and old installation
cleanup.

Windows executable, Explorer, Visual Studio, Notepad++, Git Credential Manager, DPI
and title bar behavior still require the
[manual Windows acceptance checks](development.md#manual-windows-acceptance).
