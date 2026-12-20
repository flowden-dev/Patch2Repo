# Changelog

## 1.1.0 (2026-12-20)

### Added

- New dark interface with its own icon set, a new app icon and bundled Inter and JetBrains Mono NL fonts
- Review checklist: files are marked reviewed as you visit their changes, and F8 continues into the next file
- Notes tab for `__README.html` delivery reports and `git format-patch` messages, with a commit message copy button
- Commit message copied to the clipboard after a verified apply (can be turned off)
- Scan strip with the result for every saved repository; click a square to select it
- Open in editor (Visual Studio Code, Visual Studio, Notepad++ or a custom command) and Show in Explorer
- Show spaces and tabs, Go to file, keyboard shortcut overview and an About dialog
- `Uninstall-Windows.cmd` for a complete removal
- Several patches can be opened from Explorer at once; the queue keeps numbered patches in order

### Changed

- Comparisons render in the background and the next file is prefetched, so switching files never locks the window
- Settings manage saved repositories, the code font and the editor, and show the Explorer menu state
- Setup recreates a broken private Python environment and refuses the Microsoft Store Python

### Fixed

- Files in OneDrive folders were refused as symlinks
- Git bundled with Visual Studio or GitHub Desktop was not found
- A patch opened while the first window was still starting could fail to hand over
- Repositories saved with different letter case appeared twice after a scan
- Old installed copies piled up after every menu install
- A failed Start menu shortcut reported the whole menu install as failed
- UTF-16 and BOM patches produced a misleading error, and line-ending conflicts now name the cause
- A damaged settings file stopped the app from starting; it is now set aside and replaced

## 1.0.0 (2026-11-14)

- First public release
