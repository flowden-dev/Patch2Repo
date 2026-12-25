# Repository instructions

Read README.md and docs/architecture.md before changing behavior. CLAUDE.md
points here. Keep the engine independent of Qt and test it with real disposable
Git repositories. Match four-space Python formatting and lowercase comments.

Required invariants:
- Apply never stages or commits. Commit and push run only on a user action, commit
  only the patch's paths and never reset, stash, fetch, amend, force or set upstreams
- An update runs only on a user action and only fast-forwards, through `updates.py`. It never
  merges, rebases, stashes or replaces local work, including ignored and hidden files
- The update check changes no branch, index or file. It is on by default and off per repository
- Never partially apply or auto-reverse. Undo runs only on a user action, only from the recovery
  copy, and only while every file is as the apply left it and nothing was committed or staged
- Looking up names only reads. Stop it before files of the repository change (`stop_code_tools`)
- Removing comments must leave exactly the same code; when in doubt the comment stays
- Messages for an agent only go to the clipboard. Paths in them are relative to the repository, and
  the home folder of the user is replaced
- Compare the exact immutable patch and before/after files the user reviewed; the only accepted
  difference is a file exactly as an earlier patch applied from the same window left it
- Never apply after stale review, failed checks or unresolved ambiguity
- Apply always needs a user action; the review box is ticked automatically only when the
  user turned that on and every file is reviewed
- Bind Apply to the selected repository; invalidate review on every target change
- Ask before committing files with local edits from before the patch or edits after Apply
- A write to a repository waits for other tabs' jobs on it; recheck other tabs afterwards
- Respect indexed symlink/submodule boundaries even when absent from the working tree
- No shell command interpolation, unsafe paths or safe.directory bypass
- Keep UI jobs immutable; ignore stale results and block apply during edits/jobs
- Preserve bytes, index and unrelated files; save recovery data before writes
- Settings and recovery failures must remain visible
- Commit related preferences together, close connections promptly, then update the UI
- Explorer integration is per user and preserves the default file association
- No network access except `git push` when the user asks for it and the update check for the
  repository of an open patch
- Read ZIP bundles in memory with size limits; never extract them
- Report and patch text is data: escape it when shown, never run commands from it
- The code-patcher skill (github.com/flowden-dev/skills) writes the ZIP layout and report format
  that `sources.py` and `notes.py` read; keep reading reports from its published versions
- Formatted Markdown never hides a source change, loads nothing remote and is never written back
- Render jobs never block controls; stale results are dropped
- The UI thread does not wait for Git, the disk or a comparison: use jobs, `helpers.py` and the `writer`.
  Everything must also work when no helper process can be started
- Closing cancels reads through `cancel.py`; work that writes always finishes first (`vital`)

Run `python -m ruff check .`, `python -m ruff format --check .`, and
`python -m pytest -q`. Use `QT_QPA_PLATFORM=offscreen` on headless systems.
After visible UI changes, refresh the README images with `python scripts/demo.py`.
Window shortcuts and actions live in `window.py`; per-patch behavior lives in
`review.py`.
Keep colors in `theme.C` and icons in `icons.py`. Build with `python -m build`. Windows integration must be tested on Windows;
never claim Linux mocks prove Explorer behavior. Update docs for changed limits
or safety semantics. Pin CI actions to complete commit IDs. Agents never
commit to or publish this repository. Only ChatGPT and Claude agent instruction
files belong in this repository.
