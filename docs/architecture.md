# Architecture

Python provides the patch workflow, Qt Widgets the desktop interface, and Pygments
the syntax highlighting. The Git engine is independent of the UI.

## Review lifecycle

```mermaid
flowchart LR
    open["Patch, ZIP<br>or folder"] --> find["Find the repository<br>git apply --check"]
    find --> preview["Preview in a<br>temporary work tree"]
    preview --> review["Review<br>every change"]
    review --> apply["Apply<br>recheck, recovery ZIP,<br>verify bytes"]
    apply --> commit["Commit<br>only the patch's files"]
    commit -.-> push["Push<br>(optional)"]
```

1. Expand what the user opened into patches: a file, the patches inside a ZIP
   archive (read in memory, never extracted) or the shallowest patches in a folder.
   Read each one as a bounded immutable byte string. Validate every path and compare
   the parsed file inventory with Git's NUL-delimited inventory.
2. Inspect saved repositories in a bounded background pool. Only a unique
   compatible repository is automatically selected; ties require a choice.
3. Check forward and reverse applicability. Reject existing conflicts, unsafe
   paths, unsupported file kinds, repeated paths and ambiguous application.
   Inspect staged modes as well as the filesystem to reject traversal into
   uninitialized submodules or missing/replaced indexed symlinks.
4. Snapshot affected working files and the ancestor attributes files they need.
   Point Git at an isolated temporary working tree while retaining its original
   read-only repository context, so EOL/encoding rules match actual application.
   Refuse external filters before checks and after the trial; suppress known
   filter commands during trial writes, including filters introduced by the patch.
5. Display aligned code panes, syntax, intraline changes and metadata. A patch
   draft edit invalidates previous review and requires another check.
6. On Apply, take an application lock, repeat validation and let `still_reviewed`
   compare the fresh check with the reviewed one: location, branch, effective
   attributes and file bytes. Files may also be as an earlier patch from this window
   left them. The fresh check is then what gets applied, verified and committed.
   The UI also requires the selected repository to equal the reviewed root;
   every target change invalidates the preview, including while editing a draft.
7. Save a recovery bundle before invoking Git. Apply without staging or commits;
   verify output bytes and preserve diagnostic details, including I/O failures.
8. On Commit, take the application lock again and build a commit plan: the patch's
   paths that differ from HEAD, new files to add, files ignored by `.gitignore`,
   files that had local edits before the patch and files changed after Apply. The
   user confirms the plan when it has warnings; the plan is recomputed under the lock
   and must match what the user accepted.
9. Mark new files with `git add --intent-to-add`, then run `git commit --only` with
   the patch's paths from stdin and the message from a file. Other staged work is
   untouched. If Git refuses the commit, the intent-to-add marks are removed again.
10. Push only on request, with a plain `git push` to the configured upstream.
11. Undo only on request, from the recovery bundle, while every file still is as the apply
    left it and nothing was committed or staged.

## Boundaries

| Module | Responsibility |
| --- | --- |
| `sources.py` | Patch files, ZIP bundles and folders to patches, report order |
| `patch.py` | Immutable patch, strict paths, supported format inventory |
| `binary.py` | Bounded validation of Git binary payloads |
| `git.py` | Git discovery, shell-free processes, environment, timeouts |
| `updates.py` | Compares a branch with its server and fast-forwards it |
| `cancel.py` | Cancellation of reads and their Git processes |
| `engine.py` | Checks, sandbox preview, repository detection, guarded apply, commit and push |
| `notes.py` | Delivery report and format-patch commit message parsing |
| `symbols.py` | Scopes and declarations of one source file, without a compiler |
| `lookup.py` | Declarations and references in the repository with the patch on top |
| `cleanup.py` | Finds and removes the comments a patch adds |
| `feedback.py` | Review comments and the messages for the author of a patch |
| `storage.py` | SQLite preferences/history, legacy import, recovery data |
| `integration.py` | Per-user Explorer verbs per kind, quoting, removal and old copy cleanup |
| `desktop.py` | Title bars, Explorer reveal, editor detection and commands |
| `visualstudio.py` | Opens a file at a line in a running Visual Studio |
| `diff.py` | Bounded diff alignment and syntax spans |
| `comparison.py` | One file ready to be shown: diff, colors, outline or formatted Markdown |
| `helpers.py` | Helper processes for comparisons |
| `markdown.py` | Markdown to aligned blocks, cleaned HTML and change runs |
| `formatted.py` | View for formatted comparisons and the edit preview |
| `theme.py`, `icons.py` | Palette, bundled fonts, style sheet, SVG icon engine |
| `widgets.py` | Code editor, gutters, synchronized diff panes |
| `overview.py` | Integrated change scrollbars, cached markers and count rendering |
| `components.py` | Status bar, number stepper, scan strip, repository picker, file checklist, tool palette, notes and commit views |
| `peek.py` | Windows on top of the code: hover card, declarations, references, comments |
| `codetools.py` | Connects a comparison with name lookups and review comments |
| `dialogs.py` | Settings, About, keyboard shortcuts, new comments and problem dialogs |
| `history.py` | The list of applied patches |
| `jobs.py` | A cancellable background job, and the thread that saves preferences |
| `review.py` | One patch tab: background jobs, review state, apply, commit and push |
| `window.py` | Patch tabs, job coordination between tabs, batch actions, settings |
| `app.py` | Arguments, startup, styling and single-instance handoff |

`patch`, `binary`, `git`, `engine`, `notes`, `sources`, `storage`, `diff`, `markdown`, `symbols`, `lookup`, `cleanup`, `feedback`, `comparison`, `helpers` and `visualstudio` import no Qt widgets.

Preference connections commit or roll back within a scope and close immediately.
Related settings are committed together; live UI settings change only after the
transaction succeeds. Failures remain visible in the status banner and Log tab.

## Tabs and background jobs

Each open patch is a `ReviewTab` with its own review state. Operations that touch
Git or preferences run one at a time per tab as a `Job` and disable the controls
that could change their inputs. Before a job starts, the window decides whether it
may run next to the jobs of other tabs:

| Job | Waits while another tab runs |
| --- | --- |
| Write (apply, commit, push) | Any scan, or any job on the same repository |
| Scan of all saved repositories | Any write |
| Check of one repository | A write to that repository |
| Draft parsing | Nothing |

A commit and a push change no files, so meanwhile the tab can still be read, and names can be looked up
(`files=False`). A waiting job starts as soon as the blocking job finishes. Window-wide jobs (Git
discovery, saving settings, Explorer integration) pause all tab jobs.

After a tab writes to a repository, every other tab with a review of that
repository checks again. The window remembers the files each applied patch produced
(`remember_states`). When every file is as reviewed or as remembered, the review marks
and confirmation stay; otherwise the review starts over. An Apply that was clicked
earlier waits in the tab and runs the same comparison inside the engine, so it needs no
second click. Tabs that found no fitting
repository scan again, which is how a numbered part becomes ready after the part
before it is applied. Batch apply and batch commit call the same tab methods one
after another and wait for each tab's whole apply, commit and push chain.

## Updates from the server

`updates.py` holds the Git side and knows nothing about Qt. `check` returns an `UpdateState`,
`forecast` tests the patch against the server's version in a temporary index, and `update`
fast-forwards or changes nothing.

`MainWindow` keeps one state per repository and shares it between tabs. Quiet background
checks fill the button in each tab. `ReviewTab._with_update_check` stands before Apply and
before a commit the user starts: it reuses a result from the last 30 seconds if
`history_mark` is unchanged, otherwise it asks the server, and then continues, updates or
asks. `ask_update` shows one question at a time. A batch checks all its repositories first and
passes one answer on to its tabs.

Checks run in parallel, so each started patch draws a ticket. `may_start` holds back a later
one for the same repository until the earlier one is through, which keeps patches that build
on each other in order.

Without the update, `_held` carries the reason and stops the chain after the apply, or before
the push when only the commit was asked for.

## Names and references

`symbols.CodeFile` masks comments and text with spaces of the same length, so every offset stays
valid, and finds scopes with one pass over the braces, or the indentation in Python. A name is
a declaration when the code in front of it reads like a type and the code behind it fits. This
needs no include paths or project files, which a patch does not come with. The patterns avoid nested
repetition and long headers are cut, so broken code cannot make them slow.

`lookup.Workspace` answers questions for one review. Files of the patch come from
`review.after`, all others from the working folder, and `git grep` names the files worth
reading. Candidates are ranked by the class before `.`, `->` or `::`, the class around the name,
included headers and distance. A local name stays inside its function.

`CodeTools.run` starts these questions as render-like jobs: they never block a control, and a
newer question for the same slot cancels the older one. `MainWindow.stop_code_tools` ends them in
every tab of a repository before something changes its files, because an open file cannot be replaced on
Windows.

`PeekPopup` keeps the names that were looked up in a patch as steps, like the pages of a browser. A new check
clears them. Its place is saved in the setting `places`, together with the size of the history.

The scopes for the bar above the code are computed together with the comparison. If that fails,
the bar stays empty and the comparison is shown.

## Changing the patch

An edit and the removal of comments share one path: `rebuild_files` generates the sections of the
changed files again, the result is reviewed, and it has to produce exactly the wanted bytes and leave
all other files as they were. Only then is the patch saved. A file that no longer differs from
the working folder leaves the patch. A patch opened from the history has no file, so its changes stay in the
window until **Save copy**.

`cleanup.py` takes a comment for new when its lines are new, and no removed comment with the same or a
similar text is left to match it with.

## Closing during work

Every `Job` carries a `cancel.Token`. Its thread publishes the token in a context variable,
`Git.run` registers its process there, and loops over files call `cancel.check()`.
Cancelling kills the processes and raises `Cancelled`, which derives from `BaseException` so
error handlers do not swallow it. `ReviewTab.must_finish` tells whether work is vital. If not,
the window detaches the job (`_retire`), closes the tab at once and keeps writes to that
repository waiting until the job has ended. A queued apply keeps the window open, because it
would be lost otherwise. An apply that still waits for the server keeps the window open for
the first try only.

`_missing_file` answers a scan without starting Git when a changed file exists in the
repository under neither of its names.

## Commits and pushes from other programs

`MainWindow` calls `ReviewTab.look_outside` when the window becomes active and every 1.5
seconds. The timer only compares `history_mark`, the times and sizes of HEAD, its log and the
branch files, so it starts no Git process while nothing happens. After a change,
`Engine.progress` runs as a quiet background read. A patch counts as committed when HEAD moved
on the same branch, a commit since the apply touched the patch's files, and either nothing of
them is left to commit or HEAD contains the patch. It counts as pushed when the upstream is
missing no commit. The tab then takes the same stage as after its own commit or push. Nothing
is committed or pushed because of this check; both still need a click.

The setting `commit_elsewhere` lists repositories where Patch2Repo only applies.
`MainWindow.commits_elsewhere` compares them by `path_key`. For these, `ReviewTab.apply` does
not start the commit chain, and `offers_commit` keeps them out of the main button and Commit all.
`ReviewTab.go_through` is the exception for one patch. It sets `_through` for this run and uses the
same chain, so every check of apply, commit and push still applies.

## Visual Studio

`devenv.exe /edit` hands the file to a running instance and drops the line. `visualstudio.py`
therefore looks up the instances in the running object table of Windows and calls their automation
interface with ctypes: open the file, go to the line, bring the window to the front. It prefers the
instance whose solution lies in the repository, waits up to four seconds while Visual Studio is busy, and
runs in a background job. Without a running instance, or when a step fails, the command line is used.

## Review flow in a tab

Rendering a file comparison runs in
separate render jobs that never block the UI. Each render carries a generation
number and the review it was built from; results for a stale generation or a
replaced review are dropped. After a file renders, the next visible file is
prefetched into the eight-entry cache, so F8 across files is usually instant.

Review progress is per file: a file counts as reviewed when every change block has
been shown or the user marks it. Progress resets on every check, patch load and
settings change. Apply needs the acknowledgment box. The user ticks it, or the opt-in
switch in Settings, Commit ticks it once every file is marked. Nothing
is written before the user clicks Apply or presses its shortcut.

Notes are read once when a patch file is opened. A `__README.html` next to the
patch is used only when its embedded report names the patch file. Report text is
shown as escaped plain text with `code` spans.

The report format belongs to the [code-patcher](https://github.com/flowden-dev/skills/blob/main/docs/code-patcher.md)
skill. `notes.py` reads the JSON in the `report-data` script element and ignores fields it
does not know. The [field list](https://github.com/flowden-dev/skills/blob/main/skills/code-patcher/SKILL.md#fields)
describes the data.

## Status and progress

Each tab ends with a `StatusBanner`; the start page has its own. A message with the tone
`busy` starts its animation and any other message ends it. Remarks during a running job,
such as a refused close, go through `note` and give way to the running message after a
moment, so they never stop the animation. `set_background` names work beside the message,
such as an update check, and turns the same circle. The bar shows `brief(text)`, the first
sentence without its period, and keeps the whole text in the tooltip.

A patch that does not fit is often made for a newer version. While an update check for its
repository runs, `ReviewTab._mismatch` keeps the result back and the status stays `busy`.
`updates_changed` or `update_check_ended` shows it, whichever ends the check.

`ReviewTab._doing` names the running step from the click until the chain ends. The main
button and the step list read it, so a chain never looks finished between two steps.

## Formatted Markdown

`markdown.py` parses both sides with markdown-it-py, whose tokens carry source line
ranges, and splits them into blocks: one per paragraph, heading, list item, table or
code block. Lines without a visible form, such as link definitions, get a block of their
own, so every line with content belongs to exactly one block. Blocks are compared by
source text, never by their formatted look. A pair that differs only in the source is
shown as source.

The parser's HTML passes a cleaner that rebuilds it from a small set of tags, closes
everything it opens and shows anything else as text. Image paths are resolved inside
the repository with the same checks as patch paths. Remote addresses are never requested.

`formatted.py` fills one Qt table with a row per block, so both sides stay aligned at any
width. If markup still produced a different number of rows, the blocks are shown as
source. The plain and the formatted view implement the same change navigation, and
switching carries over visited changes only when all of their lines were visited.

Editing always works on the plain text. The preview is derived from it and never written
back, so lines the user does not touch keep their exact bytes.

## Safety contract

No reset, stash, merge commit, rebase, amend, force push, partial apply, automatic
reversal, undo over newer work, whitespace repair, permissive ownership override or three-way fallback. The
branch only moves by a commit or a fast-forward the user asked for. Apply never
stages or commits. Commit and push happen only on a user action; a commit names the
patch's paths explicitly, so other staged work is never included. Git is
responsible for hunk semantics. The Python parser is an additional inventory
and path-safety gate, never a replacement patch engine. Original patch bytes
are passed on stdin, so replacing the downloaded file cannot change a review.

Display encoding never changes application bytes. Git's configured working-file
conversions are reflected in the before/after byte snapshots; no extra Python
normalization is applied to working files.
Git-format patches (including one format-patch email), binary patches, additions,
deletions and ordinary renames/copies are supported. Unsupported input is
refused explicitly; see the user guide for limits. A clean Git check establishes
textual compatibility, not whether new program behavior is correct.

The application lock coordinates this program's instances; it cannot lock an
IDE or every external Git client. Revalidation narrows the external edit race,
post-apply verification detects discrepancies, and recovery copies preserve the
pre-apply files. A disk failure or an external edit during Git's final write
cannot be made fully transactional by a desktop wrapper. No automatic rollback
is attempted because that could overwrite a newer external edit.

## A window that never waits

Python runs one thread at a time. Comparing and coloring a large file in a thread therefore makes the window
stutter, no matter how the thread is started. These rules keep it fluent:

- `helpers.py` starts one or two processes with the window. `helpers.compare` sends them the bytes of a file and
  gets plain tuples in small blocks back. The file on screen goes before work ahead of time (`Turn`). When a
  helper ends or cannot start, the same function runs in the thread that asked, so nothing depends on them.
- Editors color only the lines on screen, while painting. The Patch tab gets its text when it is opened.
- `MainWindow.writer` saves preferences, history and comments in order on one thread. Whoever reads them back in a
  job calls `settle` first. Closing waits until everything is saved.
- `engine.together` asks Git independent questions at the same time, because starting a program takes long on
  Windows. It is only for reads, and errors come in the order of the questions.
- The history opens empty and is filled by jobs: the entries, the recovery copies of earlier versions, commits
  from other programs. The files of an entry are read when it is selected.
- Containers are added to their parent before they are filled. Qt works out the styles of everything
  inside a widget again whenever the widget gets a new parent.
- `sys.setswitchinterval` is one millisecond, so a busy thread hands over sooner. Windows would cut less to
  zero. `shorten_waits` makes it keep such short waits exactly.

The entry point of the packaged app answers `--helper` before it loads Qt.

## Efficiency

Read touched files and their attribute inputs, not entire repositories. Scan at most four saved repos
at once, move Git and diff work off the UI thread, cache and prefetch render data,
bound patch/file/output sizes, and cap expensive alignment and syntax work. File lists and editors remain native Qt controls; no embedded web
runtime or remote service is required.

Diff scrolling uses a reentrancy guard around synchronization, not signal
blocking on Qt scrollbars. Qt's own viewport scroll and repaint notifications
must run for both horizontal and vertical movement. Clamping the shorter pane
does not feed its value back into the longer pane.

The confirm, commit, push and close options are persisted immediately and roll back on save
failure. Push needs a commit, so `linked_options` switches the two together. The close
option removes a tab only when the patch is committed, its branch has nothing left to push
and the tab is idle, and closes the window only when no tabs or loads remain. The last open
patch of a report with required to-do items stays open to show them.

## Patches that are already applied

`Engine.review` raises `AlreadyApplied` when only the reverse check succeeds. The tab then
calls `Engine.pick_up`, which copies the current files to a temporary folder, reverses the
patch there and returns a normal review plus its commit plan. It compares the rebuilt files
with HEAD to find edits from before the patch. A temporary index loaded from HEAD shows
whether the last commit already contains the patch; if so, there is nothing to offer. The
repository, its index and its object store are only read.

## Change overview and counts

`overview.py` derives immutable marker runs and change blocks from the aligned
Rendered lines. Gap rows never add to line counts. Both editors share one map
model; each caches and deduplicates its pixel rectangles until the file or rail
size changes. The overview subclasses QScrollBar and replaces each editor's
vertical scrollbar. Qt retains native thumb dragging and wheel handling; markers
are painted over the native track/handle. A clear strip on the thumb's left edge
allows dragging even when a marker overlaps it. Style geometry is queried once
per paint/hit-test pass, not for every marker. Scrolling reuses cached rectangles.

Marker/track navigation reuses DiffView's synchronized jump path while preserving
horizontal positions. Wheel events must not be forwarded back to the viewport:
QAbstractScrollArea already forwards them to its scrollbar. Both horizontal
scrollbars reserve equal height so unequal line widths cannot misalign the panes.

Toolbar badges and file-list counts come from the validated patch inventory. Marker
tooltips describe the visible comparison, which can differ for byte-only/EOL
changes. Limited previews do not fabricate locations. A delegate paints two
count colors without allocating widgets per file; ordinary cell text remains
available for accessibility. Overview controls expose accessible names and
keyboard navigation.
