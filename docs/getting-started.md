# Getting started

## Install or update

1. Close Patch2Repo if it is open.
2. Run `Setup-Windows.cmd` in the downloaded repository.

Setup needs Python 3.11 to 3.13 (x64), Git and an internet connection. An update keeps your settings and saved repositories.

## Set it up once

### Add your repositories

Click **Add** and choose a repository folder. Repeat this for each repository you get patches for. From then on, Patch2Repo picks the right one when you open a patch.

### Choose what one click does

Open **Settings** (the sliders icon at the top right) and go to **Commit**. Everything that changes your Git history is off at first. For the shortest route, turn on the first four switches and save.

![The Commit page in Settings with all switches on](images/settings.png)

| Switch | What it does for you |
| --- | --- |
| Tick the review box for me when I have seen all changes | You don't have to confirm the review yourself |
| Commit right after applying the patch | Uses the message that came with the patch |
| Push right after the commit | Also turns on the switch above |
| Close the tab when the patch is committed and pushed | The window closes with the last tab |

The main button now reads **Apply, commit and push**. The arrow next to it opens the same switches. A change there stays until you change it back.

If the button says **Apply patch**, one click will not commit anything. Turn on **Commit right after applying the patch**, or check that the **Commit** tab has a message.

A push needs a branch that is already on the server. Publish a new branch once from your Git client or with `git push -u origin <branch>`.

If you would rather check the commit before it leaves your computer, leave **Push right after the commit** off. The main button then changes to **Push** after the commit.

### Repositories you commit in Visual Studio

If you commit and push some repositories in Visual Studio or another Git program, tell Patch2Repo once. Tick them in **Settings → Repositories**, or open the menu next to the main button and choose **Only apply in …** while a patch for that repository is open.

- In these repositories the main button reads **Apply patch** and only changes the files. The commit message is copied, and **Copy** in the **Commit** tab copies it again.
- For a small change you don't want to open Visual Studio for, click **Apply, commit, push** beside it or press <kbd>Alt</kbd>+<kbd>Enter</kbd>. This patch then goes all the way with its commit message. The setting does not change.
- All other repositories follow the switches above. One ZIP can contain both kinds, and **Apply all** treats each one correctly.
- Leave the window open while you commit. Patch2Repo notices your commit and push, and with **Close the tab when the patch is committed and pushed** on, the tab closes by itself.

![The bottom bar with Apply patch, Apply, commit, push and Close](images/once.png)

If you committed but did not push yet, you can also click **Push** in Patch2Repo, or **Push all** for several repositories.

### Repositories other people push to

Before it applies a patch, Patch2Repo asks the server whether your branch is missing commits. If nothing is missing, you don't notice the check. Otherwise you decide:

![The question shows the missing commits and offers Apply only, Update and Cancel](images/update.png)

- **Update and apply** gets the new commits first and then continues with everything you clicked. If the update changes a file of the patch, you review the patch once more.
- **Apply only** changes your files and nothing else. Commit and push wait, because the server would refuse the push.
- **Cancel** changes nothing.

You can also update earlier with the **Update** button next to the repository. This helps when a patch does not fit because it was made for a newer version. While the server is being asked, a circle turns at the bottom right.

Is a repository only yours, or do you not want the question there? Switch it off in **Settings → Repositories**, in the menu next to the main button, or with the box in the question.

### Get patches from an AI agent (optional)

The [code-patcher](https://github.com/flowden-dev/skills/blob/main/docs/code-patcher.md) skill teaches Claude, Codex and other coding agents to deliver changes as a ZIP for Patch2Repo.

1. [Install the skill](https://github.com/flowden-dev/skills#install) in your agent.
2. Give the agent access to your repository and mention the skill in your request, for example: "Use code-patcher. Add a search field to the order list."
3. Download the ZIP and open it as described below. You don't need to unpack it.

The commit message is already filled in. With the switches above on, one click applies, commits and pushes the change.

## Handle a patch

Right-click the patch, ZIP or folder in Explorer and choose **Open with Patch2Repo**.

![The three steps in the window: Next change, the review box and the main button](images/steps.png)

1. Click **Next change** until every file in the list has a green check. The button tells you when it continues with the next file or the next patch.
2. The review box ticks itself. If you left that switch off, tick it yourself.
3. Click **Apply, commit and push**.

The bar at the bottom of the window shows what is running. While the circle at the right end turns, wait: a push can take a few seconds. It turns green when everything is done and red when something went wrong.

![A push is running: the main button and the bar at the bottom show it](images/push.png)

With **Close the tab when the patch is committed and pushed** on, the patch closes after the push. It stays open if something went wrong or if its report has a required to-do, such as a database script to run. The to-do list then opens by itself. Read it and click **Close** right beside the main button, or press <kbd>Ctrl</kbd>+<kbd>Q</kbd>.

![After the last step the to-do list is in front and the Close button is green](images/todo.png)

A patch with a single change counts as reviewed as soon as it is shown, so the main button is ready right away.

### Several patches in one ZIP

Each patch gets a tab. **Next change** continues into the next tab, so you can review the whole ZIP without touching the tabs. Then click **Apply all** at the top. It follows the same switches: with commit and push on, every patch is applied, committed and pushed in order. It stops at the first problem.

You can also go through the tabs one by one and click the main button in each. Every patch then gets its own commit and push. You don't have to wait in between, even if the patches are for the same repository: the next one starts when the one before is done.

### Applied but not committed

If you closed a patch before the commit, open the same patch or ZIP again. Patch2Repo sees that the changes are already in your files and offers **Commit** or **Commit and push**. For several patches, click **Commit all**.

### Markdown files

Markdown opens formatted, with the changes marked. Click **Raw text** above the comparison to see the plain file, and click it again to go back.

![A README shown formatted, before and after the patch](images/markdown.png)

### Understand the code

Hover a name to see where it is declared and what its comment says. <kbd>Ctrl</kbd>+click opens the declaration in a small window, and <kbd>Shift</kbd>+<kbd>F12</kbd> lists every place that uses the name. An amber ring means the patch does not change that place, which is how you spot a forgotten caller. <kbd>Esc</kbd> closes the window.

### Send comments back

Click beside a line number, write what you think and press <kbd>Ctrl</kbd>+<kbd>Enter</kbd>. When you are through, click **Copy comments** and paste the message into your chat.

### Change something first

Click **Edit** above the file, correct the result on screen and click **Save to patch**. Your version is written into the patch file. In a Markdown file, the formatted result appears next to the text while you type. Without automatic confirmation, tick the review box again before you apply.

## When it does not continue

| What you see | What to do |
| --- | --- |
| The main button is gray | Review the remaining files, or tick the review box |
| No repository fits | Add the right one, or apply the earlier patch first if the parts build on each other |
| The patch does not fit your code any more | Click **Copy for Claude** in the bar at the bottom and paste the message into your chat |
| It does not build after the apply | Copy the build output, click the stars to the right of the code and then **Copy message** |
| You want the files back | Click **Undo apply**. It works until you change, stage or commit one of them |
| Several repositories fit | Pick one in the list or click its green square |
| It says the repository has an update | Click **Update and apply**, or **Apply only** if you want to stay on your version |
| It says the repository could not be checked | You are offline or the sign-in failed. Try again, or click **Apply anyway** |
| The button says **Not in sync** | You and the server both have new commits. Pull in your Git program, then click **Check** |
| It asks before committing | The patch touches files you had already changed. Your changes would be part of the commit |
| The commit stops for a message | The patch came without one. Type it in the **Commit** tab |
| The push fails | Your commit is safe on your computer. Publish the branch or pull first, then click **Push** |

**Recovery folder** in **History** opens the folder with the original files from before each apply.

## Shortcuts worth learning

These five cover a whole patch. Hover any button to see its shortcut, or press <kbd>F1</kbd> for the full list.

| Shortcut | Same as |
| --- | --- |
| <kbd>F8</kbd> / <kbd>Shift</kbd>+<kbd>F8</kbd> | **Next change** / **Previous** |
| <kbd>Alt</kbd>+<kbd>R</kbd> | The review box |
| <kbd>Ctrl</kbd>+<kbd>Enter</kbd> | The main button |
| <kbd>Ctrl</kbd>+<kbd>Shift</kbd>+<kbd>Enter</kbd> | **Apply all**, then **Commit all** |
| <kbd>Ctrl</kbd>+<kbd>Q</kbd> | **Close** |

The [user guide](user-guide.md) describes everything else.
