# Safety and supported inputs

The application uses Git's own patch parser and working-tree apply engine.
It checks forward and reverse applicability and compares Git's NUL-delimited
file inventory with its own conservative review inventory. A check succeeds only
when the forward operation works and the reverse operation does not.

Patches apply as complete units. No `--reject`, `--3way`, `--unsafe-paths`,
whitespace fixing or staging are used, and Apply never commits. Git ownership checks
remain enabled. Inherited `GIT_*` routing/configuration variables are removed;
Git is launched directly without a shell. Local repository configuration remains
in effect, with strict whitespace matching and optional Git locks/fsmonitor
disabled explicitly for the read/review workflow. Automatic lazy object fetching
is disabled. External content filters are refused, not executed.

## Supported

- Git-format unified diffs with default `a/` and `b/` prefixes
- Single `git format-patch` messages (commit metadata is not applied)
- Text, Git binary literal/delta payloads, additions, deletions, ordinary renames/copies
- Spaces and UTF-8 filenames, byte-preserving legacy text contents, missing final newlines
- Normal repositories, unborn branches and linked worktrees
- Local modifications when ordinary Git application remains unambiguous
- Patches read from ZIP archives in memory; folders searched without following links

The preview uses the same Git directory/configuration and an explicitly isolated
working tree containing affected files and ancestor `.gitattributes` files.
Relative `core.attributesFile` paths retain their original location. EOL,
`working-tree-encoding` and `ident` conversion follows Git in both preview and
Apply; the preview therefore shows the actual converted working-file bytes.
Git may still refuse incompatible input; the tool never enables whitespace-ignore
or manual line-ending repair. A patch that changes attributes follows Git's
normal attribute-loading order, including its cached rules for that operation.
Mode changes are accepted when the whole patch is unambiguous; pure mode-only
patches that pass both check directions are refused.

## Explicitly refused

Combined merge diffs, traditional non-Git patches, zero-context patches requiring
`--unidiff-zero`, custom path stripping, nested repository traversal, submodule
pointer changes, symlinks/junctions, affected hard links, special file modes,
sparse checkouts, case-only renames, repeated or overlapping paths across file
blocks, file/directory replacements, Windows-reserved filenames and unsafe paths.
Affected paths with external Git filters, including LFS, are refused. Known filter
commands are also disabled during the isolated trial, then the resulting attributes
are checked to reject filters introduced by the patch itself. Filter driver names
that collide with Git's `unset`/`unspecified` output are handled conservatively.
Symlinks and junctions are detected through their reparse tags. OneDrive placeholders,
deduplicated files and other reparse points that do not redirect paths are treated as
ordinary files.
The index is checked for submodule and symlink boundaries even if their working
directories/files have been removed or replaced. Unrelated indexed submodules
and symlinks do not prevent patches to ordinary files.
A multi-commit series touching the same file must be exported as one cumulative
diff. Binary `files differ` messages without actual patch data are not applicable.

Patches saved as UTF-16 or with a UTF-8 byte order mark are refused with a message
that names the encoding; PowerShell's `>` redirection and some editors produce them.
When a check fails because the patch and a file use different line endings, the error
says so instead of only showing Git's context mismatch.

These are explicit scope limits. Unsupported inputs receive an error; they are
not skipped, partially applied or silently converted.

## Resource limits

| Resource | Limit |
| --- | --- |
| Patch bytes | 32 MiB |
| File changes | 2,000 |
| Saved repositories / simultaneous probes | 50 / 4 |
| Individual affected file | 32 MiB |
| Affected file bytes per snapshot | 256 MiB |
| Expanded binary payload sizes per patch | 256 MiB across both directions |
| Side-by-side text | 2 MiB per side; 20,000 lines; 10,000 characters per line |
| Syntax coloring | 512 KiB of decoded text per side |
| Raw source preview | 2 MiB (larger input is visibly marked as truncated) |
| Draft editing | 512 KiB, UTF-8 with LF; text must round-trip through the editor |
| Formatted Markdown | 512 KiB and 6,000 lines per side; 40 images of up to 8 MiB each |
| Cached comparisons | 8 files/encoding combinations |
| Git captured output | 8 MiB per stream |
| Git index inventory | 64 MiB stdout; staged modes checked without reading tracked file contents |
| Check/read command / apply process timeout | 45 / 120 seconds |
| Open patch tabs | 30 |
| Patches per ZIP archive or folder | 30 |
| ZIP entries / bytes read per archive | 5,000 / 256 MiB |
| Folder entries searched / depth | 5,000 / 2 levels below the folder |
| Commit hooks / push | 300 / 180 seconds |
| Source file in a name search | 2 MiB |
| Files / references per name search | 400 / 500 |
| Time for declarations / references of a name | 6 / 12 seconds |
| Applied patches in the history | 5,000 |
| Patches with saved review comments | 300 |
| Message for an agent | 60,000 characters |

Limit checks protect normal desktop responsiveness. Git's compressed binary
payload framing, bounded zlib expansion and delta result sizes are validated
before Git sees them. Comparisons of files are prepared in up to two helper processes. They get the bytes over a pipe, for a
Markdown file also read its pictures from the repository, write no files and use no network. They end with the
window. No sandbox should be inferred for arbitrary local Git
configuration or for every possible resource-exhaustion input. Use trusted Git
installations and repositories.

## Concurrency and failure

Snapshots are immutable bytes. Apply checks the patch again and compares the affected
files' content and modes, the resulting files, the branch, the repository location and the
effective attributes with the review. Commits, staged files and index refreshes by other
programs do not matter as long as the affected files are the same. When another program holds
Git's index lock, checks and commits wait up to three seconds before they give up.

A file may also differ from the review when it is exactly as an earlier patch, reviewed and
applied in the same window, left it. The patch then still has to apply in full, and Git
accepts moved lines but no changed context. Any other difference stops the apply and asks
for a new review.

The engine checks the files, HEAD, branch, staged content, configuration and attributes
once more after saving recovery data, immediately before invoking Git.
The UI separately verifies the selected repository matches the review's root,
including when Apply is invoked through a shortcut. Changing repositories during
draft editing discards the old review while preserving the draft itself.

One write runs at a time in a repository. A push to one repository does not hold up an apply or a
commit in another one. An OS-held application lock coordinates this app's processes. It does not lock
external editors or all other Git clients. The unavoidable final race with an
external writer, process termination and storage failure means an absolute
transaction/zero-conflict guarantee would be misleading. A final mismatch is
reported and recovery copies remain available; the tool never automatically
rolls back over newer edits.

## Undo

Undo runs only when you click it. It takes the application lock, reads the recovery copy and
refuses unless all of these hold:

- Every file of the patch is byte for byte as the apply left it, and deleted files are still gone
- No commit since the apply touched one of these files
- None of them is staged, unless it already was before the apply
- The repository is on the same branch
- The recovery copy matches the hashes in its manifest

All originals are written next to their targets first and then moved into place, so a full disk
changes nothing. If a file cannot be replaced, for example because a program holds it open, the
files done so far get the applied version back. The result is compared with the recorded hashes.
Folders that end up empty are removed, as Git does it. The index is never written.

## Looking up names and other tools

Hover, declarations and references read the files of the review and, for the rest of the repository,
`git grep` and the working files. Nothing is run, compiled or sent anywhere. These reads are
cancelled before an apply, an update or an undo changes files of the repository. A commit and a push leave
the files alone, so you can keep reading during them.

Review comments and the history are stored in the preferences database on your computer. Messages
only go to the clipboard, and only when you click. Paths are written relative to the repository,
and your home folder is replaced by `~`.

Removing new comments rewrites the patch like an edit does. Two independent readers have to agree
on what a comment is, and the remaining code has to be identical, for Python also as a syntax
tree. The old patch goes to `patch-edits` first.

Closing a tab or the window cancels reads and ends their Git processes. Work that writes,
including the steps between an apply and its commit or push, is never cancelled.

A successful apply is verified against the preview and repository identity/index.
This verifies the expected working-file transformation, not program correctness.

## Commit and push

Committing is a separate step that only runs when the user asks for it, either
directly or through the switch that commits right after applying. The commit is built with
`git commit --only` and the patch's paths, so content staged for other paths is
neither committed nor unstaged. New files are marked with `git add --intent-to-add`
first; when Git refuses the commit, for example because a hook rejects it, those
marks are removed again and nothing else changes.

Before committing, the plan lists files whose working copy already differed from
HEAD before the patch, files that changed after Apply and new files matched by
`.gitignore`. Any of these needs the user's confirmation, and the plan is computed
again under the application lock and must match. Detached HEAD, unfinished merges
or rebases, index conflicts and a missing Git identity refuse the commit. Messages
keep lines that start with `#`; only outer blank lines and trailing spaces are
removed. Commit hooks and signing configured for the repository run as usual.

Push runs `git push` for the current branch only when it has an upstream, and only while
the branch of the commit is still checked out. It never
forces, never sets an upstream and never fetches or merges. Push, an update and a check
you started yourself let Git prompt for credentials, so a credential helper such as Git
Credential Manager can show its sign-in window. Other Git calls keep prompts off.

## Updates from the server

The check runs `git ls-remote` for the upstream of the current branch. Only when the server
has a commit you don't have, it downloads the objects with an empty refmap. No ref except
`FETCH_HEAD`, no index and no working file changes, so the check can be cancelled at any time.
It runs for the repository a patch belongs to, never for all saved ones, and not at all when
you switched it off.

An update needs your click. It then:

1. Takes the application lock and confirms that branch and HEAD are the ones that were checked.
2. Refuses if a file of the update has staged, unstaged or untracked changes. It also looks at
   ignored files and at files marked `assume-unchanged` or `skip-worktree`, which Git itself
   would replace or miss.
3. Runs `git merge --ff-only --no-overwrite-ignore` with the exact commit you were shown.
   Autostash and submodule recursion are off, whatever your Git settings say.
4. Records the new position of the upstream branch, as a fetch would.

If Git stops halfway, for example because a program locks a file or a Git LFS download fails,
Patch2Repo puts back the files that already hold the server's version. They had no local
changes before. A file with any other content is left alone and named in the message.

An update runs your repository's content filters and the `post-merge` hook, just like
`git pull`. It is never cancelled, so closing the window waits for it.
