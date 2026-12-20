# Validation

This record describes local checks for version **1.1.0** on **2026-12-20**.
It does not represent a hosted CI run or native Windows acceptance.

| Check | Result |
| --- | --- |
| Environment | Python 3.13, Git 2.43.0, PySide6 6.8.3; Linux x86_64 |
| Regression suite | 215 passed; 2 skipped |
| Ruff lint and formatting | Passed |
| Source distribution and wheel | Built; fonts and icons included in the wheel |
| Application smoke test | Passed from source and from the installed wheel |
| PyInstaller onedir build | Built and smoke-tested on Linux |
| README images | Rendered by `scripts/demo.py` from the actual Qt application |

The skipped cases need the native Windows registry, Start menu shortcuts and
`CommandLineToArgvW`. They run in the Windows CI jobs.

The suite covers real Git application, index and history preservation, repository
scanning, local edits, stale reviews, unsafe paths, attributes and encodings, binary
patches, recovery failures, draft editing, scroll synchronization, change navigation
across files, review progress, the patch queue, delivery report parsing, commit
message copying, editor commands, Git discovery, reparse point handling and old
installation cleanup.

Windows executable, Explorer, Visual Studio, DPI and title bar behavior still require
the [manual Windows acceptance checks](development.md#manual-windows-acceptance).
