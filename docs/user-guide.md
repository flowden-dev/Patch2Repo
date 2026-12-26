# User guide

New here? The [getting started guide](getting-started.md) covers setup and the usual workflow. This page describes every feature.

## Open patches

- Right-click a `.patch`, `.diff` or `.mpatch` file, a ZIP archive or a folder in Explorer and choose **Open with Patch2Repo**. Right-clicking the empty space inside a folder works too.
- Drop files, ZIP archives or folders onto the window, or press <kbd>Ctrl</kbd>+<kbd>O</kbd> for patches and archives and <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>O</kbd> for a folder.

Opening a patch never applies it. Every patch gets its own tab, like in a browser. <kbd>Ctrl</kbd>+<kbd>Tab</kbd> and <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>Tab</kbd> switch between them, <kbd>Ctrl</kbd>+<kbd>W</kbd> closes one. Opening a patch that is already open switches to its tab. Up to 30 patches can be open at once. You can select several items in Explorer and open them together; they all land in the same window.

### ZIP bundles

Patch2Repo reads a ZIP archive directly, without extracting it. It takes the patches in the top-most folder that contains any, so a bundle that wraps everything in one folder works as well. The `changed-files` and `database-upgrades` folders of a delivery bundle are skipped. When the bundle has a `__README.html` report, its patches open in the order the report lists them, and each tab gets the summary, to-do list and commit message for its patch. Otherwise the order is by name, with numbers sorted naturally (`2-…` before `10-…`).

The [code-patcher](https://github.com/flowden-dev/skills/blob/main/docs/code-patcher.md) skill for AI agents creates ZIPs in this layout:

```text
__README.html                        report with commit messages and to-dos
shop-api.patch                       one patch per repository
changed-files/                       complete copies of the changed files
database-upgrades/                   SQL or migration scripts, only if a live database has to change
```

If a task needs another script that you run once, it has its own folder named after its purpose. Patch2Repo never runs scripts from a ZIP. The to-do list in the **Notes** tab says when to run them.

Damaged members, encrypted members and files over 32 MiB are skipped with a note in the Log tab. The rest of the bundle still opens.

### Folders

For a folder, Patch2Repo looks for patches in the folder itself and up to two levels below, and uses the shallowest level that has any. Hidden folders, `.git`, `changed-files`, `node_modules`, `build`, `dist` and links are skipped, and the search stops after 5,000 entries.

## Pick the repository

The first row of a patch has the repository and its buttons. The row below shows the name of the patch, its size, its title and the ZIP it came from. Add each repository once with **Add**. Subfolders resolve to the repository root. When a patch opens, every saved repository is checked with Git, four at a time, and the row of squares next to the selector shows the result:

| Square | Meaning |
| --- | --- |
| Green | The patch fits |
| Red | The patch does not fit these files |
| Amber | The patch is already applied, or it applies in both directions |
| Outline | The repository could not be checked, for example because the folder is gone |

A single fit is selected and checked automatically. When several repositories fit, the selector gets an amber border and you pick one. Hover a square for details, or click it to select that repository. **Scan** (<kbd>F6</kbd>) repeats the search and **Check** (<kbd>F5</kbd>) rebuilds the preview for the selected repository.

If no repository fits and an earlier tab is not applied yet, the status bar names that patch. Numbered parts often build on each other: after each apply, patches that did not fit are scanned again, so `02-…` becomes ready once `01-…` is applied.

## Review

The left pane is your current file, including uncommitted edits. The right pane is the result of applying the patch in a temporary folder that uses your repository's Git settings, so line endings and encodings match what Apply will write. Removed lines are red, added lines are green, and the exact characters that changed are brighter. Hatched rows are alignment gaps and have no line number.

Each pane's scrollbar doubles as a map of the whole file: red marks on the left lane, green on the right, ticks at every tenth of the file. Click a mark to jump there, or drag the thumb by its left edge.

**Next change** (<kbd>F8</kbd>) moves to the next change. At the end of a file it continues into the next file, and when every file is reviewed, into the next patch that still needs a review. The button says where it leads: **Next change**, **Next file**, **Next patch** or **Back to start**. **Previous** (<kbd>Shift</kbd>+<kbd>F8</kbd>) goes back. The change you are on is highlighted in the line-number gutter.

The file list is a checklist. A file is marked reviewed when you have visited each of its changes, or when you click its circle, click **Reviewed**, press <kbd>Space</kbd> in the list or <kbd>Ctrl</kbd>+<kbd>Space</kbd> anywhere. The bar above the list shows progress, and the icon on the patch's tab shows where it stands. Marks are a navigation aid. The **I have reviewed the changes** box (<kbd>Alt</kbd>+<kbd>R</kbd>) is the confirmation Apply needs, and it turns cyan once every file is marked. With **Tick the review box for me when I have seen all changes** on, it is ticked for you at that moment and cleared again when you unmark a file.

Other tools above the comparison:

- **Find in code** (<kbd>Ctrl</kbd>+<kbd>F</kbd>) searches the pane you used last, then the other pane.
- **Filter files** (<kbd>Ctrl</kbd>+<kbd>P</kbd>) narrows the list; <kbd>Enter</kbd> or <kbd>↓</kbd> opens the first match.
- **Raw text** (<kbd>Alt</kbd>+<kbd>M</kbd>) appears for [Markdown files](#markdown-files).
- The pilcrow button (<kbd>Alt</kbd>+<kbd>W</kbd>) shows spaces and tabs, useful for Python indentation.
- The encoding menu changes how text is displayed. File and patch bytes are never converted.
- **Open in editor** (<kbd>Ctrl</kbd>+<kbd>E</kbd>) opens the file at the current line. Before Apply that is the current file; afterwards it is the patched file. A Visual Studio that is already running is used, preferably the one that has the repository open.
- **Show in Explorer** (<kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>E</kbd>) selects the file in Explorer.

Binary files and files beyond the display limits show their size and SHA-256 hash instead of text. The **Patch** tab shows the raw patch, and **Log** shows Git's output and the scan results.

## Understand the code

The icons to the right of the code belong to the names and lines you are reading. The bar above each pane shows the class and function you are in.

| What you want | How |
| --- | --- |
| Declaration and comment of a name | Hover it |
| The declaration with the code around it | <kbd>Ctrl</kbd>+click, <kbd>F12</kbd> or right-click and **Show declaration** |
| Every place that uses the name | <kbd>Shift</kbd>+<kbd>F12</kbd> or right-click and **Find references** |

![References of a function, with the list on the left and the code on the right](images/references.png)

The window opens over the comparison and keeps your place in the review. Drag its title to move it and its edges to resize it. It opens at the same place and size next time, also after a restart. All of it shows the repository as it is after the patch. The list has these marks:

| Mark | Meaning |
| --- | --- |
| Green check | The patch adds or changes this line |
| Amber ring | The patch does not change this line. Check whether it should |
| Cyan braces | A declaration. They are amber when the patch changes another declaration of the name, such as the function but not its header |

Click **… not changed** to see only the amber ones. The arrow keys move through the list. <kbd>Enter</kbd> shows the place in the comparison if its file is part of the patch, otherwise in your editor. You can look up names inside the window in the same three ways. The arrows at the top left, <kbd>Alt</kbd>+<kbd>←</kbd> and <kbd>Alt</kbd>+<kbd>→</kbd>, or the side buttons of your mouse go back and forward through the names you looked up in this patch. <kbd>Esc</kbd> or a click outside closes the window.

This works for C, C++, C#, Java, JavaScript, TypeScript, Go, Rust, Python, AutoIt, assembler, SQL and shell or CMake scripts. Patch2Repo reads the code itself and does not compile it, so it needs no project setup. The price is that it can pick the wrong one of several functions with the same name, and it cannot see names that a macro builds. Names from a library are not found unless the library is in the repository. Files Git ignores are left out. For very common names the search stops early and says so.

## Review comments

Click beside a line number, or press <kbd>Ctrl</kbd>+<kbd>M</kbd>, to write a comment. Select several lines first to comment on all of them. <kbd>Ctrl</kbd>+<kbd>Enter</kbd> or a click somewhere else saves it, <kbd>Esc</kbd> drops it. Lines with a comment have a mark that opens it again.

![Writing a comment on a line](images/comments.png)

**Copy comments** (<kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>M</kbd>) puts all of them on the clipboard as one message. It names the patch, the repository and the commit, and quotes each line, so the author of the patch does not have to look anything up. The speech bubbles in the palette list your comments and jump to them.

Comments are saved for this exact patch and come back when you open it again. They stay on your computer until you paste them somewhere.

## Remove comments the patch adds

The crossed-out bubble in the palette (<kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>K</kbd>) lists the code comments that the patch adds. Choose **This file** or **Whole patch**, untick the ones you want to keep, and click **Remove**.

![The list of new comments with a check box for each](images/cleanup.png)

- Comments that were there before stay, also when the patch moves or rewords them.
- Comments that tools read stay as well, for example `noqa`, `NOLINT`, `#region` or a license line. Python docstrings are not comments and are never listed.
- After the removal, the code before and after is compared. A comment that cannot go without changing code stays, and the status bar says so.

The result is saved into the patch like an [edit of your own](#edit-the-result). **Put them back** in the status bar takes it back.

## Markdown files

`.md` and `.markdown` files open formatted, with headings, lists, tables, code and images. Both versions sit side by side, block by block. Changed blocks are red or green, and the words that changed are brighter. A new or deleted file uses the full width. **Next change**, search and the change map work as they do in code.

![A README shown formatted, before and after the patch](images/markdown.png)

**Raw text** (<kbd>Alt</kbd>+<kbd>M</kbd>) switches to the plain text and back. You stay at the same change, and changes you have already seen stay seen. The switch applies to all open patches until you close the app.

Formatting does not hide changes:

- A change that looks the same when formatted, such as `*` instead of `_`, is shown as source text.
- A changed link or image address appears in amber below the block. Hover a link to see its address.
- Comments, link definitions and front matter are visible.
- When a change only adds or removes blank lines, a note below the comparison says so.

Images are shown when they are in the patch or the repository. Nothing is loaded from the internet, so badges appear as text. Files over 512 KiB or 6,000 lines open as raw text.

## Notes and commit messages

![The Notes tab with a summary, a to-do list and checks](images/notes.png)

If the patch comes with a `__README.html` delivery report that names it, the **Notes** tab shows the report's title, what changed, the to-do list, open issues, checks and the commit message. For a single patch file the report has to sit in the same folder; in a ZIP bundle it sits next to the patches. Reports for other patches are ignored. For `git format-patch` emails, the commit message comes from the email itself.

code-patcher writes this report for you. If you want to create reports with your own tool, its [field list](https://github.com/flowden-dev/skills/blob/main/skills/code-patcher/SKILL.md#fields) describes the format.

Required to-do items put a count on the tab. The status bar repeats how many are open after Apply, the commit and the push. When nothing else is left to do, the **Notes** tab opens by itself with the list at the top.

**Copy** beside the message, here and in the **Commit** tab, puts it on the clipboard. <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>C</kbd> does the same from anywhere. After a verified apply it is copied automatically; you can turn that off in **Settings → Commit**.

## Edit the result

Press <kbd>F2</kbd> or **Edit** above a file to change what the file will look like after the patch. The Compare view turns into an editor with the file's full result. <kbd>Ctrl</kbd>+<kbd>S</kbd> saves your version into the patch, <kbd>Esc</kbd> leaves without saving.

On save, Patch2Repo rewrites only that file's section of the patch, checks the new patch against the repository and confirms that it produces exactly your text and leaves every other file as before. The patch file is then overwritten. The old bytes go to `patch-edits` in the data folder first. A patch inside a ZIP bundle is replaced inside the archive, and its copy in `changed-files` is updated too. The review confirmation is cleared, so check the change and confirm again before applying. With **Tick the review box for me when I have seen all changes** on, the edited file counts as reviewed because you wrote it.

In a Markdown file, the formatted result is shown next to the text and updates while you type. Click a block in it to jump to its lines. **Raw text** hides it.

![Editing a README with the formatted result beside it](images/markdown-edit.png)

Editing works for text files up to 4 MiB in UTF-8, UTF-16 or Windows-1252, with LF or CRLF line endings kept as they were. Deleted, renamed and binary files stay read-only. If the patch file changed on disk since you opened it, nothing is saved.

## Edit a draft

In the **Patch** tab choose **Edit draft** to fix a patch before applying it. Editing works for UTF-8 patches with LF line endings up to 512 KiB. Keep the hunk line counts valid, then choose **Check edited draft**. The patch file on disk is never changed; **Save copy** writes the current bytes to a new file.

## Apply

<kbd>Ctrl</kbd>+<kbd>Enter</kbd> or **Apply patch** repeats every check, compares the repository with the reviewed snapshot, saves a recovery ZIP and applies the same bytes through Git. The working files are then compared with the preview.

Apply changes working files only. New files stay untracked until you commit, nothing is staged, and unrelated local work is kept. When a check fails there is no force option: get a patch made for your current files, or resolve the difference in your editor first.

When another open patch targets the same repository, it is checked again after each apply and after each commit. If its files are unchanged, its review marks and confirmation stay. If the other patch touched the same files, the preview is rebuilt and needs a new review.

### Undo an apply

**Undo apply** (<kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>Z</kbd>) puts back the files from before, byte for byte, and brings the review back. It is offered until the patch is committed. If one of the files was changed, staged or committed since, or the repository is on another branch, nothing happens and the status bar says why. You can also undo from the [history](#history), after the patch was closed.

### When a patch does not fit or does not build

**Copy for Claude** appears in the status bar when a patch does not fit. It copies one message with Git's error, the part of the patch that fails, and your current code at that place. Paste it into the chat with the author of the patch.

For a failed build or another problem, copy the output first, then click the stars in the palette (<kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>A</kbd>). Output that looks like an error is filled in for you, otherwise describe the problem. The message contains the code around every place in the repository that the output names, and what the patch changes there.

Paths outside the repository are shortened, so your user name does not end up in the message. Read it before you send it if your code is private.

## Updates from the server

When a patch is open, the button next to the repository shows how your branch compares with its server:

| Button | Meaning | Click |
| --- | --- | --- |
| Checking… | The server is being asked. If the patch does not fit, the result waits for the answer | |
| Up to date | You have every commit from the server | Checks again |
| Update 3 | Three commits are missing. The tooltip lists them | Updates now |
| Not in sync | Both sides have commits the other does not have | Shows the details |
| Not checked | The server did not answer. The tooltip says why | Tries again and may ask you to sign in |

**Apply** asks the server once more, unless it was asked within the last 30 seconds and nothing happened since. If commits are missing, it shows them and asks what to do. **Apply only** is remembered until the server has something newer. **Commit** asks as well when commits arrived after the apply.

An update moves your branch forward to the commit you were shown, like `git merge --ff-only`. Your uncommitted work stays. The update is refused if it would replace a file you changed, a new file Git does not know yet, an ignored file, or a file you hid with `--assume-unchanged` or `--skip-worktree`. If you have commits that are not on the server and the server has new ones too, Patch2Repo does not merge them. Do that in your Git program.

Submodules keep their version. The Log tab names those with a newer one.

Branches without an upstream and a detached HEAD are applied without a question. To switch the check off for a repository, use **Settings → Repositories** or **Check … for updates before applying** in the menu next to the main button. Patch2Repo then never contacts the server of that repository, except when you push.

## Commit and push

![The Commit tab after applying a patch](images/commit.png)

After a verified apply the main button reads **Commit**. <kbd>Ctrl</kbd>+<kbd>Enter</kbd> commits with the message from the **Commit** tab, where you can edit it first. **Use report message** brings back the report's version.

A commit contains only the files of that patch, including deletions and new files. Other staged changes stay staged and other edits stay in the working tree. Before committing, Patch2Repo checks what the commit would contain and asks first when:

- a file already had uncommitted edits before the patch, so those edits would be committed too,
- a file changed after Apply,
- a new file matches `.gitignore`, so it is left out.

A commit is refused while HEAD is detached, during a merge or rebase, or when Git does not know your name and email yet. If the files already match the last commit, for example because you committed them in another client, nothing is committed. Commit hooks run as usual; when a hook rejects the commit, files Patch2Repo marked for adding are unmarked again.

When you open a patch that is already in your files, Patch2Repo checks whether the last commit contains it. If not, the tab opens ready to commit.

Commits you make in Visual Studio or another Git program count too. Patch2Repo notices them within a few seconds or when you switch back to its window, and offers **Push**. If the commit took only some of the patch's files, it offers **Commit** for the rest. A push you make elsewhere is noticed the same way.

**Push** sends the branch to its upstream with a plain `git push`. It uploads every commit on the branch that the server does not have yet. Patch2Repo never forces a push and never creates an upstream. A branch without one has to be published once from your Git client. When the remote has commits you do not have, the push stops and your commit stays local. Click **Push** to retry a failed push.

### Status bar

The bar at the bottom of the window shows the last result: green for an action that worked, blue for information, amber for something to check, red for a failure. Hover it for the full message, or click **Details** after an error to read it in the Log. While work is running, a circle turns at the right end, a line moves along the bar and, after two seconds, the elapsed time appears. Questions to the server run beside your review and turn the same circle. The main button names the running step, for example **Pushing…**.

Once you click Apply, the right side of the bar lists **Apply**, **Commit** and **Push** with a check for every finished step. Push is left out when the branch has no upstream and **Push right after the commit** is off. The list is hidden in narrow windows.

**Close** at the end of the bar above (<kbd>Ctrl</kbd>+<kbd>Q</kbd>) closes the patch, and the window when it was the last one. It turns green when the patch is done.

You can close a tab or the window at any time while Patch2Repo only reads files or checks repositories. During an apply, a commit, a push or while an edit is saved into the patch, closing has to wait. Git's credential helper handles sign-in; Git Credential Manager may show its sign-in window the first time.

The menu next to the main button has four switches, also in **Settings → Commit**. All are off at first:

| Switch | Effect |
| --- | --- |
| Tick the review box for me when I have seen all changes | Every change counts as seen once it was on screen |
| Commit right after applying the patch | The main button applies and commits, with only the files of the patch |
| Push right after the commit | A plain push to the upstream branch, never a forced one. It needs the switch above, so the two change together |
| Close the tab when the patch is committed and pushed | Without an upstream branch, the commit is enough. The window closes when no patches are left |

The menu also has **Only apply in …** for the repository of the open patch. Use it for repositories you commit and push in another program. The commit and push switches do not apply there, and **Commit all** leaves them out. **Settings → Repositories** shows the same choice for all saved repositories.

When a change is too small to look at in Visual Studio, click **Apply, commit, push** beside the main button, or press <kbd>Alt</kbd>+<kbd>Enter</kbd>. This patch is then committed and pushed here, with the message from the **Commit** tab and all the usual checks. If you applied it already, the button reads **Commit and push**. The setting stays as it is. The shortcut works in every repository, whatever the switches say.

Errors, refused commits, failed pushes and patches without a commit always keep the tab open. So does a required to-do item from the report. When a bundle has several patches, only its last open tab stays for the reminder.

## Several patches at once

With two or more tabs open, **Apply all**, **Commit all** and **Push all** appear in the header when they have something to do.

**Apply all** (<kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>Enter</kbd>) applies every patch whose review you confirmed, in tab order, and commits or pushes each one too when those switches are on. It stops at the first problem and tells you where. Patches for the same repository keep their review when only the earlier ones changed their files.

**Commit all** commits every applied patch with its own message, across all repositories, in tab order. It also pushes each one when **Push right after the commit** is on. <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>Enter</kbd> does this when nothing is left to apply.

**Push all** pushes every committed patch, no matter which program made the commit. If one push fails, the others still run, and the tab with the failed push stays open. The same shortcut does this when nothing is left to commit.

## History

**History** (<kbd>Ctrl</kbd>+<kbd>H</kbd>) lists every applied patch with its date, repository and commit. The search finds words in the title, the repository, the commit and the names of the changed files. Below the list are the buttons for the selected patch and its files with the changed lines in each.

![The history with a search field, and below it the buttons and files of the selected patch](images/history.png)

**Open patch** opens a patch again, even if you deleted the file. **Undo** puts the files back under the same conditions as **Undo apply**. When you committed a patch in another program, its commit is looked up while the window is open. This covers the 200 newest patches. The history is filled once with the recovery copies of earlier versions and keeps the last 5,000 patches.

## Recovery copies

Before every write the app saves a ZIP in `%LOCALAPPDATA%\Patch2Repo\backups`. **Recovery folder** in **History** opens the folder.

| Entry | Content |
| --- | --- |
| `reviewed.patch` | The exact bytes that were checked and applied |
| `manifest.json` | Repository path, branch and commit, before and after hashes and modes for each file |
| `before/000000.bin`, … | Original bytes of each existing affected file |

A `before_sha256` of `null` means the file did not exist; an `after_sha256` of `null` means the patch deletes it. **Undo apply** and the history use these copies as long as nothing changed since. After that, recover by hand: save any edits made since, compare the current files with the manifest's after hashes, and copy the needed originals back. Patch2Repo does not do this for you, because it could overwrite newer work. ZIPs stay until you delete them and may contain private source.

## Keyboard shortcuts

<kbd>F1</kbd> opens this window. The three steps at the top are all a patch needs.

![The keyboard shortcuts window](images/shortcuts.png)

## Settings

**Settings** (<kbd>Ctrl</kbd>+<kbd>,</kbd>) has four pages.

**General** covers the Git executable, the code font and size, and the editor used by **Open in editor**. Git is found automatically in the Git for Windows folders, on `PATH`, and in Visual Studio or GitHub Desktop. For the editor, the field **Program** shows the one that is used. **Auto** picks Visual Studio Code, Visual Studio, Notepad++ or Notepad, in that order. Editors are found through their install folders, the Windows registry and `PATH`. When an editor sits somewhere unusual, choose its program file with **Browse**; that path wins over detection. A custom command can use `{file}` and `{line}`, for example `"C:\Tools\editor.exe" --line {line} "{file}"`. For Cursor, Windsurf, VSCodium, Sublime Text, Zed, JetBrains IDEs, Notepad3 and EmEditor, the program alone is enough. Batch files are not accepted as editors.

**Commit** holds the switches described above and one that copies the commit message after Apply.

**Repositories** lists the saved repositories with two boxes each. **Check for updates** asks the server for new commits before a patch is applied. **Only apply** is for repositories you commit and push in another program. **Remove** takes the selected ones off the list, **Remove missing folders** those that were moved or deleted. The folders themselves are never changed.

**System** has the Windows context menu and the storage folder. Tick where **Open with Patch2Repo** should appear: patch files, ZIP archives, folders. **Install** adds the menu for your Windows account. After that, a changed tick takes effect when you save, **Repair** registers the ticked entries again and **Remove** takes them all out. **Open folder** opens the folder with the settings, the recovery copies and the log.

## Updating and removing

Close the app and run `Setup-Windows.cmd` again from the newer source. For a standalone build, start the new version and choose **Settings → System → Repair**. Older installed copies are cleaned up the next time the app starts.

`Uninstall-Windows.cmd` removes the Explorer menu, the Start menu shortcuts, the private Python environment and the installed copies, then asks whether to delete settings and recovery copies too. **Remove** in **Settings → System** and the **Remove context menu** Start menu shortcut remove only the menu.

Settings live in `%LOCALAPPDATA%\Patch2Repo\preferences.sqlite3`, and `application.log` in the same folder rotates at 1 MiB. A damaged settings file is renamed and replaced with a fresh one, so the app still starts. On Linux the folder is `$XDG_DATA_HOME/patch2repo`.

### Coming from Patch to Repo 1.1

Patch2Repo is the new name of Patch to Repo. On the first start it copies the settings and saved repositories from `%LOCALAPPDATA%\PatchToRepo` and moves the recovery copies over. Setup removes the old program files and the old **Review and apply patch** menu entry; the old folder keeps a copy of the old settings until you delete it. Repositories and the Git path saved by the earlier AutoIt version are still imported from `HKCU\Software\PatchToRepo`.
