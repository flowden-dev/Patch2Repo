# Changelog

## Unreleased

## 1.10.1 (2026-12-26)

### Added

- A turning circle at the bottom right while the tool works, also while it asks the server for updates in the background
- **Recovery folder** in **History** opens the folder with all recovery copies

### Changed

- When a patch does not fit, the result waits until the server has answered. Until then the status bar shows that the repository is being checked for updates
- The status bar has short status texts without the words Info and Note. The full message of an error is in the tooltip, in the Log and on the Commit page
- The repository with **Scan**, **Check**, **Add** and **Open** is the first row of a patch. Name, size and title of the patch are below it
- The pages of a patch are ordered **Compare**, **Notes**, **Commit**, **Patch**, **Log**, and so are <kbd>Ctrl</kbd>+<kbd>1</kbd> to <kbd>Ctrl</kbd>+<kbd>5</kbd>
- Buttons that belong together all show their text. In narrow windows they all show only the icon
- Tooltips read like **Apply (Ctrl+Enter)**, and the tooltip of a patch tab starts with the full file name
- **Settings → System** has the titles **Windows context menu** and **Storage folder**
- The code font size in Settings has visible buttons
- The review box goes away after the apply, and the Commit page has its own button only where the main button does not commit
- Same margins on all pages, one font for all buttons, and less text on the start page

### Removed

- **Copy commit message** from the bottom bar. The Commit and Notes pages and <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>C</kbd> still copy it
- **Recovery** from the bottom bar, see **History**

### Fixed

- A patch that was partly committed in another program ended in an internal error. The status bar now shows how many files are left

## 1.10.0 (2026-12-25)

### Added

- Back and forward arrows in the windows for declarations and references. They go through the names you looked up in this patch, also with <kbd>Alt</kbd>+<kbd>←</kbd>, <kbd>Alt</kbd>+<kbd>→</kbd> and the side buttons of the mouse
- These windows can be moved and resized. They open much larger and come back where you left them, with more room for the code than for the list
- A right-click menu for names inside these windows
- The files in **History** are a real list with language, folder and changed lines. Select files and press <kbd>Ctrl</kbd>+<kbd>C</kbd> to copy their paths

### Changed

- The window stays fluent while patches are applied, committed and pushed. Large files are compared in helper processes, and Git answers several questions at once
- A push no longer holds up other repositories: you can apply and commit the next patch right away
- You can read the code, change files and look up names while a patch is committed or pushed
- **History** opens at once. Entries, recovery copies and commits come in while the window is open
- In **History** the buttons are above the details of the patch
- **Find usages** is now **Find references**
- Settings explain themselves without the small print. The switches have clear names, the editor in use is shown in the field **Program**, and the Git version is only in About
- Opening a bundle builds the tabs faster and one after another
- The buttons above the code react to the mouse

### Fixed

- The saved code font was only used after opening Settings, not when a patch was opened
- The windows for declarations and references and the editor for results ignored the code font

## 1.9.0 (2026-12-25)

### Added

- **Apply, commit, push** next to the main button for repositories set to **Only apply**. It takes this one patch all the way with the commit message that came with it, and the setting stays as it is. The shortcut <kbd>Alt</kbd>+<kbd>Enter</kbd> does the same in every repository
- **Close** at the end of the bottom bar, or <kbd>Ctrl</kbd>+<kbd>Q</kbd>. It closes the patch, and the window with the last one. It turns green when a patch is done
- When everything is done and the report still has something for you to do, the **Notes** tab opens by itself with that list at the top
- A tool palette to the right of the code
- Hover a name to see its declaration and comment, taken from the patched version. <kbd>Ctrl</kbd>+click, <kbd>F12</kbd> or a right-click opens the declaration in a small window that <kbd>Esc</kbd> closes
- **Find usages** (<kbd>Shift</kbd>+<kbd>F12</kbd>) lists where a name is used in the repository. An amber ring marks the places the patch does not change, and one click shows only those
- The class and function you are in, above each side of the comparison
- Review comments: click beside a line number and write. **Copy comments** puts all of them into one message. They are still there when you open the patch again
- **Remove code comments the patch adds**, for one file or the whole patch, with a list to choose from. Comments that were there before stay, and so do those that compilers and linters read
- **Undo apply** puts back the files from before, as long as nothing was changed, staged or committed since
- **Copy for Claude** when a patch does not fit: one message with the error, the part that fails and your current code. For a failed build, copy the output first and click the stars in the palette
- **History** (<kbd>Ctrl</kbd>+<kbd>H</kbd>) lists applied patches with date, repository and commit. Search it, open a patch again or undo an apply. It starts with the recovery copies of earlier versions

### Changed

- **Open in editor** goes to the current line in a Visual Studio that is already running. It uses the window that has the repository open
- Cursor, Sublime Text, Zed, JetBrains IDEs and a few others open at the current line when the custom command only names the program
- The keyboard shortcuts window has three columns with the new shortcuts
- The buttons at the bottom lose their text before they run out of space

### Safety

- Undo writes only after it has compared every file with the result of the apply. If one file cannot be written, all of them keep the applied version
- Looking up names only reads, and it stops before anything writes to the repository
- Removing comments compares the code before and after. If anything else would change, the comment stays

## 1.8.0 (2026-12-25)

### Added

- Before a patch is applied, Patch2Repo asks the server whether the branch has new commits. If it does, you choose: update first, apply without updating, or cancel. **Apply all** asks once for all repositories
- An **Update** button next to the repository shows how many commits are missing and installs them. It also helps when a patch was made for a newer version than yours: update, and the patch is checked again
- You can switch the check off for single repositories in Settings → Repositories, in the menu next to the main button, or in the question itself. It is on for all others
- The question tells you whether the update changes files of the patch and whether the patch still fits afterwards
- If someone pushed between your apply and your commit, **Commit** offers the update too

### Changed

- When you apply without the update, commit and push wait for you, because the server would refuse the push
- A push that is refused because of newer commits on the server says so, and no longer suggests to click Push again
- Several patches for one repository keep the order in which you started them
- Edits in the result are kept when the repository changes in the background

### Safety

- An update only moves the branch forward. It never merges, rebases, stashes or overwrites a file you changed, including ignored files and files hidden from Git. If it cannot finish, your files are put back

## 1.7.0 (2026-12-24)

### Added

- **Only apply** for single repositories: tick the ones you commit and push in Visual Studio or another program, in Settings → Repositories or in the menu next to the main button. Patch2Repo never commits there on its own, and all other repositories keep the one-click route
- Commits from Visual Studio, GitHub Desktop or any other Git program are noticed. The main button then changes to **Push**
- **Push all** pushes every committed patch, across all repositories. A failed push does not stop the others
- A patch or ZIP that is committed but not pushed offers **Push** when you open it again

### Changed

- Close when done keeps a committed patch open until it is pushed, here or in another program. On a branch without an upstream it still closes after the commit
- Tabs show patch names without the file extension, and Apply all, Commit all and Push all only appear when they have something to do
- A push is refused when the repository has been switched to another branch since the commit

### Fixed

- With Push after commit off and Close when done on, the tab closed after the commit, before you could push

## 1.6.0 (2026-12-24)

### Added

- A patch that is already applied but not committed can be committed after you open it again. This works for ZIPs with several patches too
- The README and guides explain how to get patches from an AI agent with the code-patcher skill

### Changed

- You can go through several patches for the same repository one after another, even while the one before is still being committed or pushed. The next patch waits, is checked again and keeps your review if only the earlier patches changed its files
- You can close a tab or the window while Patch2Repo only reads. The read is cancelled right away. Only an apply, a commit, a push or a save still has to finish
- Opening patches needs far fewer Git calls, because repositories without the patched files are skipped early
- When an apply stops before it changes anything, your review stays and you can try again
- A patch that stops fitting names the file with the conflicting lines
- Close when done now waits until the patch is committed, and pushed when Push after commit is on
- Push after commit turns on Commit after apply. Turning off Commit after apply turns off Push after commit
- After an apply without a commit, the status bar says that the change is not committed yet and what to click

### Fixed

- Applying the next patch for the same repository failed with "The repository changed since review", and the review was lost
- Git activity from other programs, such as Visual Studio refreshing its status, counted as a change and blocked the apply
- When another program held Git's index lock for a moment, the check or the commit failed right away. Patch2Repo now waits up to three seconds
- With Commit after apply off and Close when done on, patches and the window closed after the apply and left the changes uncommitted

## 1.5.0 (2026-12-24)

### Added

- An animation while work is running: a spinner, a moving line and the elapsed time in the status bar
- The status bar lists Apply, Commit and Push and marks the finished steps
- After the last step, the status bar says that you can close the window

### Changed

- The status bar is now at the bottom of the window
- Green in the status bar now means that an action worked. Hints about the next click are blue
- The main button shows Applying, Committing or Pushing with a spinner while that step runs

### Fixed

- During a push, the main button showed a green Committed and looked finished
- A message during a running step, such as a refused close, replaced the progress message for good
- The Ready message at startup could cover the error of a patch that did not open

## 1.4.0 (2026-12-22)

### Added

- Markdown files open formatted, before and after the patch side by side, with changed blocks and words marked. Raw text (Alt+M) switches to the plain file and back
- Editing a Markdown file shows the formatted result next to the text while you type

### Changed

- Removed hint texts from the keyboard shortcuts window and from the Commit and Repositories pages in Settings

### Fixed

- Previous and Next looked active while a file was being edited

## 1.3.0 (2026-12-22)

### Added

- Labeled Previous and Next buttons above the comparison. Next says whether it leads to the next change, file or patch
- Confirm when all files are reviewed: an optional switch that ticks the review box after the last change, so one click can apply, commit and push
- Settings show what the main button will do with the chosen switches
- A getting started guide

### Changed

- The Explorer entry is Open with Patch2Repo for patch files, ZIP archives and folders. Run setup again to update it
- The keyboard shortcuts window starts with the three steps every patch needs and lists the rest in aligned rows
- Edit comes before Reviewed above the comparison
- Settings and the menu next to the main button use the same names for the same switches
- Status messages name the button to click
- Close when done keeps the last patch of a report open while the report has required to-do items
- Shorter README

### Fixed

- The clear icon in the search fields and the close icon on patch tabs were off center
- The main button showed "commit _push" instead of "commit & push"
- A search field stayed red after its text was cleared
- Required to-do items were not repeated after a push

## 1.2.0 (2026-12-22)

Patch to Repo is now called Patch2Repo.

### Added

- Tabs: every open patch gets its own tab, and patches opened from Explorer while you review land in new tabs
- ZIP bundles and folders open directly, one tab per patch, in the order the bundle's `__README.html` lists them
- Commit from the app: only the patch's files are committed with the message from the report, which you can edit in the new Commit tab
- Optional push after commit, plus Commit after apply and Close when done switches next to the Apply button
- Apply all and Commit all for every patch that is ready, across repositories (Ctrl+Shift+Enter)
- F8 continues into the next patch once the current one is reviewed
- A patch that needs an earlier one is checked again after each apply and becomes ready by itself
- Other tabs on the same repository are checked again after an apply or commit and keep their review marks when their files did not change
- Required to-do items from the report are repeated after Apply and after the commit
- Settings choose which Explorer menu entries are installed: patch files, ZIP archives, folders
- A program file can be chosen for Visual Studio Code, Visual Studio and Notepad++
- Edit the result of a file in the Compare view (F2) and save it into the patch (Ctrl+S). Only that file's section of the patch is rewritten, a copy of the old patch is kept, and a patch inside a ZIP bundle is updated in place together with its `changed-files` copy

### Changed

- Settings are split into General, Commit, Repositories and System pages; the data folder button moved to System
- About shows only the version details and a GitHub link, and About and Keyboard shortcuts no longer have a Close button
- Settings, saved repositories and recovery copies move from `%LOCALAPPDATA%\PatchToRepo` to `%LOCALAPPDATA%\Patch2Repo` on the first start; the old menu entry and program files are removed by setup
- The Python package is `patch2repo`, so the app starts with `python -m patch2repo`
- The window opens maximized, and a patch opened from Explorer brings it to the front without changing its size

### Fixed

- YAML files such as `.github/workflows/ci.yml` could not be compared (`Token.Literal.Scalar.Plain`), which dropped the whole review. Unknown token types now use their closest known color, and a coloring failure only turns the colors off
- Notepad++ could be reported as missing although it was installed. It is now also found through the registry, `PATH` and Scoop, and its program file can be chosen in Settings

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
