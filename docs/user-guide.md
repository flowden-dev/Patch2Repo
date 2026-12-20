# User guide

## Open a patch

- Right-click a `.patch`, `.diff` or `.mpatch` file in Explorer and choose **Review and apply patch**.
- Drop a file onto the window, or press <kbd>Ctrl</kbd>+<kbd>O</kbd>.

Opening a patch never applies it. Patches that arrive while you are reviewing wait in a queue, sorted by name so numbered patches (`01-…`, `02-…`) come in order. The amber **Next** button in the header shows how many are waiting; <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>O</kbd> opens the next one. You can select several patches in Explorer and open them together. Once the current patch is applied, the next patch you open replaces it directly.

## Pick the repository

Add each repository once with **Add**. Subfolders resolve to the repository root. When a patch opens, every saved repository is checked with Git, four at a time, and the row of squares next to the selector shows the result:

| Square | Meaning |
| --- | --- |
| Green | The patch fits |
| Red | The patch does not fit these files |
| Amber | The patch is already applied, or it applies in both directions |
| Outline | The repository could not be checked, for example because the folder is gone |

A single fit is selected and checked automatically. When several repositories fit, the selector gets an amber border and you pick one. Hover a square for details, or click it to select that repository. **Scan** (<kbd>F6</kbd>) repeats the search and **Check** (<kbd>F5</kbd>) rebuilds the preview for the selected repository.

## Review

The left pane is your current file, including uncommitted edits. The right pane is the result of applying the patch in a temporary folder that uses your repository's Git settings, so line endings and encodings match what Apply will write. Removed lines are red, added lines are green, and the exact characters that changed are brighter. Hatched rows are alignment gaps and have no line number.

Each pane's scrollbar doubles as a map of the whole file: red marks on the left lane, green on the right, ticks at every tenth of the file. Click a mark to jump there, or drag the thumb by its left edge.

<kbd>F8</kbd> moves to the next change and continues into the next file when the current one is done. <kbd>Shift</kbd>+<kbd>F8</kbd> goes back. The change you are on is highlighted in the line-number gutter.

The file list is a checklist. A file is marked reviewed when you have visited each of its changes, or when you click its circle, press <kbd>Space</kbd> in the list or <kbd>Ctrl</kbd>+<kbd>Space</kbd> anywhere. The bar above the list shows progress. Marks are a navigation aid. The **I have reviewed the changes** box (<kbd>Alt</kbd>+<kbd>R</kbd>) is the confirmation Apply needs, and it turns cyan once every file is marked.

Other tools above the comparison:

- **Find in code** (<kbd>Ctrl</kbd>+<kbd>F</kbd>) searches the pane you used last, then the other pane.
- **Filter files** (<kbd>Ctrl</kbd>+<kbd>P</kbd>) narrows the list; <kbd>Enter</kbd> or <kbd>↓</kbd> opens the first match.
- The pilcrow button (<kbd>Alt</kbd>+<kbd>W</kbd>) shows spaces and tabs, useful for Python indentation.
- The encoding menu changes how text is displayed. File and patch bytes are never converted.
- **Open in editor** (<kbd>Ctrl</kbd>+<kbd>E</kbd>) opens the file at the current line. Before Apply that is the current file; afterwards it is the patched file.
- **Show in Explorer** (<kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>E</kbd>) selects the file in Explorer.

Binary files and files beyond the display limits show their size and SHA-256 hash instead of text. The **Patch** tab shows the raw patch, and **Log** shows Git's output and the scan results.

## Notes and commit messages

If the patch sits in a folder with a `__README.html` delivery report that names this patch, the **Notes** tab shows its title, what changed, the to-do list, open issues, checks and the commit message. Required to-do items put a count on the tab. Reports for other patches are ignored. For `git format-patch` emails, the commit message comes from the email itself.

**Copy commit message** (<kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>C</kbd>) puts it on the clipboard. After a verified apply it is copied automatically; you can turn that off in Settings.

## Edit a draft

In the **Patch** tab choose **Edit draft** to fix a patch before applying it. Editing works for UTF-8 patches with LF line endings up to 512 KiB. Keep the hunk line counts valid, then choose **Check edited draft**. The patch file on disk is never changed; **Save copy** writes the current bytes to a new file.

## Apply

<kbd>Ctrl</kbd>+<kbd>Enter</kbd> or **Apply patch** repeats every check, compares the repository with the reviewed snapshot, saves a recovery ZIP and applies the same bytes through Git. The working files are then compared with the preview.

Apply changes working files only. New files stay untracked, nothing is staged, and unrelated local work is kept. When a check fails there is no force option: get a patch made for your current files, or resolve the difference in your editor first.

**Close after apply** is remembered. The window closes only after a verified apply and stays open on errors or when patches are queued.

## Recovery copies

Before every write the app saves a ZIP in `%LOCALAPPDATA%\PatchToRepo\backups`. **Recovery** in the bottom bar opens the folder.

| Entry | Content |
| --- | --- |
| `reviewed.patch` | The exact bytes that were checked and applied |
| `manifest.json` | Repository path, before and after hashes and modes for each file |
| `before/000000.bin`, … | Original bytes of each existing affected file |

A `before_sha256` of `null` means the file did not exist; an `after_sha256` of `null` means the patch deletes it. To recover by hand, save any edits made since, compare the current files with the manifest's after hashes, and copy the needed originals back. There is no automatic restore, because it could overwrite newer work. ZIPs stay until you delete them and may contain private source.

## Settings

**Settings** (<kbd>Ctrl</kbd>+<kbd>,</kbd>) covers the Git executable, the code font and size, automatic commit message copying, the editor used by **Open in editor**, saved repositories and the Explorer menu.

Git is found automatically in the Git for Windows folders, on `PATH`, and in Visual Studio or GitHub Desktop. For the editor, **Auto** picks Visual Studio Code, Visual Studio, Notepad++ or Notepad, in that order. A custom command can use `{file}` and `{line}`, for example `"C:\Tools\editor.exe" --line {line} "{file}"`. Batch files are not accepted as editors.

**Forget missing folders** cleans up repositories that were moved or deleted. Forgetting a repository never touches its files.

## Updating and removing

Close the app and run `Setup-Windows.cmd` again from the newer source. For a standalone build, start the new version and choose **Settings → Install / repair menu**. Older installed copies are cleaned up the next time the app starts.

`Uninstall-Windows.cmd` removes the Explorer menu, the Start menu shortcuts, the private Python environment and the installed copies, then asks whether to delete settings and recovery copies too. **Settings → Remove menu** and the **Remove context menu** Start menu shortcut remove only the menu.

Settings live in `%LOCALAPPDATA%\PatchToRepo\preferences.sqlite3`, and `application.log` in the same folder rotates at 1 MiB. A damaged settings file is renamed and replaced with a fresh one, so the app still starts. On Linux the folder is `$XDG_DATA_HOME/patch-to-repo`. On first start, repositories and the Git path saved by the earlier AutoIt version of Patch to Repo are imported from `HKCU\Software\PatchToRepo`.
