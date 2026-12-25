# Lean panel

One page in your browser that shows the state of this project and runs the usual Git and Lean commands for you. Version 0.4, 25 December 2026. Written by Claude at Larry's request.

It is a second, narrower front panel over the same two programs that VS Code drives: Git, which talks to GitHub, and Lean. VS Code does not need to be open. Close a file in VS Code before you edit it in the panel, so that two editors do not hold different versions.

## Start and stop

The panel's own files (`panel.py` and the folder `page`) may lie inside the project, in a folder `panel`, or anywhere else, for example in Dropbox. The project itself must not lie in Dropbox.

**From a terminal.** This always works.

1. Open the project in VS Code. In the menu bar click **Terminal**, then **New Terminal**.
2. Type `python3` and a space. Drag the file `panel.py` from the Finder into the terminal, so that its address appears. Press Return.
3. The terminal prints a few lines, and your browser opens the panel's page. Leave the terminal open.

**From the Finder.** Where the file `Start Panel.command` is present: double-click it. A Terminal window opens; leave it open. Kept outside the project, the launcher takes the project named in a file `project-folder.txt` beside it (one line, for example `~/_Lean/TestProject`), and otherwise `_Lean/TestProject` in your home folder.

To stop, press **Quit** at the top right of the page. The terminal then says that the panel has stopped.

Starting the panel a second time does no harm: it opens the page of the panel that is already running.

If macOS asks whether `python3` may accept incoming network connections, either answer will do: the panel is reached only from this Mac.

## What the page shows

- **Top row.** The project, the branch you are on, and five boxes: what is waiting on your Mac, what is new on GitHub, GitHub's last rebuild of this branch, the pull request of this branch, and Lean. A box that reads "Could not look" means that the panel could not reach GitHub, not that there is nothing there. The reason stands in the left column, under **On GitHub**.
- **Buttons.** The button for the natural next step is coloured.
- **Left.** The results (theorems, definitions) of the open file with their state, the files, GitHub's side, and the latest recorded changes.
- **Middle.** The file. You can edit Lean files and text files. Lean rechecks as you type, without saving.
- **Right.** What Lean knows before and after the line the cursor is on, and Lean's messages.
- **Bottom.** The last action. **Show commands** lists every command the panel ran and what it answered.

The marks in the list of results:

| Mark | Meaning |
|---|---|
| ✓ | Complete. For a theorem: proved, and the note says which axioms it uses |
| ○ | Open: the proof is missing (`sorry`) |
| △ | Proved from something that is not: it rests on an open result, on an error, or on an axiom of your own |
| ✗ | Lean reports an error in it |

Lean itself supplies these states. For each result the panel asks Lean which axioms it depends on, exactly as `#print axioms` does.

## The buttons, and the commands behind them

| Button | What it does | Commands |
|---|---|---|
| Get latest | Looks at GitHub and brings new changes of this branch to your Mac | `git fetch --prune origin`, then `git merge --ff-only` |
| Check whole project | Lets Lean check every file, as GitHub does after each push | `lake build` |
| Save (above the file) | Writes your edits to the file | none |
| Record my change | Records the chosen files on your Mac, with your name, the time and a message. Git calls this a commit | `git add`, then `git commit` |
| Send to GitHub | Copies your recorded changes to GitHub. Git calls this a push | `git push -u origin BRANCH` |
| Undo my edits | Puts chosen files back as last recorded | `git checkout HEAD -- FILE` |
| Branch | Switches branch, or starts a new one | `git checkout BRANCH`, `git checkout -b NEW` |
| Copy report for Claude | Copies a description of the state and of the last commands, for pasting into a chat | `git status`, `git --version`, `lake --version` |

A change of yours passes through four states: edited, saved, recorded, sent. The box "Your Mac" says how much is waiting in each.

If your Mac and GitHub have both recorded changes, **Get latest** offers to put yours after GitHub's (`git rebase`). If both changed the same lines, Git cannot do that by itself. The panel then withdraws the attempt (`git rebase --abort`) and leaves everything as it was.

## Reading a proof

Click a line of a proof. The right column shows what is known and what remains to be shown, before that line and after it. Lines that are new after the step are tinted.

- For a line that ends a statement with `:= by`, or a step of a `calc` chain proved with `by`, the panel shows what has to be shown after `:=`.
- For a step proved by a single formula there is no before and after, and the panel says so.

## Typing symbols

As in VS Code: type a backslash and a name. `\otimes` gives ⊗, `\to` and a space give →, `\<>` gives ⟨⟩. Tab completes a name. When the cursor is beside a symbol, the line above the file says how that symbol is typed.

## What the panel never does

- It never adds a change of yours to `main`. On `main`, **Record my change** asks for the name of a new branch, and **Send to GitHub** refuses.
- It never merges a pull request. That stays on GitHub's page, as your joint decision.
- It never deletes a file or a branch.
- It never reads, stores or shows your GitHub token. Git fetches it from the keychain, as before.
- It listens only on this computer (address `127.0.0.1`), and each start makes a new key that the page must present.
- It changes things only through the commands in the table above and `git rebase`. To read the state it also runs Git's reading commands (`git status`, `git log`, `git diff`, `git for-each-ref`, `git ls-files`, `git rev-parse`, `git rev-list`, `git config --get`), Lean's own server (`lake serve`), and `curl` for GitHub's public information about pull requests and rebuilds.

When Git is in a state the panel does not know (a half-finished merge, a conflict, no branch), every button refuses and the page says so. Press **Copy report for Claude** and paste the report into your chat.

## Limits of this version

- Lean's display is plain text: no hovering over a name, no completion of names.
- Pull requests and rebuild results come from GitHub's public information, which the panel reads with the program `curl` from `api.github.com`. Git itself uses another address, `github.com`. A firewall can therefore let one through and stop the other: allow `curl` to reach `api.github.com`. For a private repository they are not shown.
- For a project that uses Mathlib, the panel does not fetch Mathlib's compiled files. Until they are on the Mac it refuses **Check whole project** and tells Lean not to build them.
- New files cannot be created in the panel.
- Tested on Linux with Chrome and with Python 3.8, 3.9 and 3.13. Also with two projects that use Mathlib (Lean 4.35.0 and 4.37.0-rc2). On 20 December 2026 it ran on an Intel Mac with macOS Sonoma, in Firefox: reading, editing, Save, Record and Send. On 23 December 2026 it was started, from inside the project, on a Mac with an Apple chip. On 24 and 25 December 2026 it went through Save, Record and Send, and through a trial with a project that uses Mathlib, on that Mac and on a second Intel Mac (macOS Sonoma, Firefox). Not yet tried in Safari.

## For whoever maintains it

- `panel.py` is the whole program: Python 3.8 or later, standard library only.
- `page/` is the page. `page/editor.bundle.js` is built from `src/editor-entry.js`; see `src/README.md`.
- `tests/test_panel.py` runs the program against a stand-in for GitHub: `python3 panel/tests/test_panel.py`. The Lean tests need `lake` on the PATH.

Third-party parts: the editor is CodeMirror 6 (MIT licence, by Marijn Haverbeke and others). The table of symbol abbreviations, `page/abbreviations.json`, comes from the Lean 4 extension for VS Code (package `@leanprover/unicode-input`, Apache-2.0 licence), and the typing rules follow that package. The licence texts are in `THIRD-PARTY-LICENSES.md`.
