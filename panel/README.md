# Lean panel

One page in your browser that shows the state of this project and runs the usual Git and Lean commands for you. Version 0.10.1, 31 December 2026. Written by Claude at Larry's request.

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

**A newer version of the panel.** The panel lies inside the project, so **Get latest** can bring a newer version of it, and so can a change of branch. The panel that is running stays what it was. The page then says so: the band of that action ends with "A newer version of the panel (…) is on your Mac now", and the bottom row goes on saying it. To use the newer version, click **Quit**, then start the panel again. The first line in the terminal and the bottom row of the page then name the new version.

If macOS asks whether `python3` may accept incoming network connections, either answer will do: the panel is reached only from this Mac.

## What the page shows

- **Top row.** The project, the branch you are on, and five boxes: what is waiting on your Mac, what is new on GitHub, GitHub's last rebuild of this branch, the pull request of this branch, and Lean. A box that reads "Could not look" means that the panel could not reach GitHub, not that there is nothing there. The reason stands in the left column, under **On GitHub**. The box **Pull request** shows what the pull request asks of its readers, if it says so; a click on its number shows the pull request on the panel's own page (see "A pull request on the panel's page").
- **Buttons.** The button for the natural next step is coloured. **Review** puts the review in the place of the three columns below; see "The review: what to read before a merge".
- **Left.** The results (theorems, definitions) of the open file with their state, the files with the buttons **New file …** and **Today's log** above them, GitHub's side with the work that waits there, and the latest recorded changes. Work that someone else has put on GitHub carries the mark **new** until you have looked at it.
- **Middle.** The file. You can edit Lean files and text files. Lean rechecks as you type, without saving.
- **Right.** What Lean knows before and after the line the cursor is on, then **At the cursor**: what Lean says about the name, the tactic or the symbol the cursor is on. Below that, Lean's messages. **Copy this line for Claude** is explained under "Reading a proof", **At the cursor** under "What a name means".
- **Bottom.** The last action, and at the right the version of the panel that is running, for example "Lean panel 0.10.1 (31 December 2026)". **Show commands** lists every command the panel ran and what it answered. **Sound** and **Notifications** are explained in the next section.

The marks in the list of results:

| Mark | Meaning |
|---|---|
| ✓ | Complete. For a theorem: proved, and the note says which axioms it uses |
| ○ | Open: the proof is missing (`sorry`) |
| △ | Proved from something that is not: it rests on an open result, on an error, or on an axiom of your own |
| ✗ | Lean reports an error in it |

Lean itself supplies these states. For each result the panel asks Lean which axioms it depends on, exactly as `#print axioms` does.

## Waiting, and knowing when it is over

Some things take long enough to walk away from: GitHub's rebuild after **Send to GitHub** or after a merge, Lean reading Mathlib for the first time, **Check whole project**, the first start of Lean on a Mac that has to download it, and **Fetch Mathlib**.

- **While it lasts.** The box concerned (GitHub's rebuild, or Lean) shows a stripe that moves along its lower edge, and a clock that counts up. A button you pressed shows the same stripe until its action has finished. After **Send to GitHub** the box GitHub's rebuild waits at once, before GitHub has listed the rebuild.
- **When it ends.** The box changes colour, pulses three times, and carries the mark **new** until you click the box or the next wait in it begins. The band under the buttons says what ended and how long it took; after a wait of 20 seconds or more, or when the page was not in front, that band stays until you close it. The box GitHub's rebuild keeps showing how long GitHub took.
- **When the page is not in front** (another tab, another program). The title of the browser's tab changes as well, for example to "✓ Rebuild passed", and goes back a few seconds after you return. With **Notifications: on**, at the bottom of the page, a notification is sent as well. The first press asks the browser for its permission, and a sample is sent as soon as the page is no longer in front. Whether a notification appears on the screen depends on the browser and on the Mac's settings.
- **Sound.** With **Sound: on**, at the bottom of the page, two short notes mark the end of a wait, whether the page is in front or not: rising when it ended well, falling when it did not. Pressing the button plays the rising notes as a sample. The Mac's volume sets how loud they are. A browser lets a page make a sound only after you have clicked or typed in it, so a wait that ends before you have touched a newly opened page ends silently.

Apart from GitHub's rebuild and the fetch of Mathlib, a wait shorter than five seconds ends without any of this. In Lean's box the count starts afresh with each keystroke, so the time given is the time since your last keystroke, and a check that ends within five seconds of it is not announced. There is one exception. If Lean had kept you waiting five seconds or more before that keystroke, the end is announced all the same, without a time (the page cannot know whether the keystroke made Lean begin again). "Ready" in Lean's box means that Lean has checked the text as it stands in the editor now.

After **Send to GitHub** the panel asks GitHub about the rebuild every ten seconds when its readings are signed (see **How often the panel reads GitHub** below), so the end shows some ten seconds late. When they are not signed it asks after ten seconds and then most closely around the time that the last rebuild took: the end of a rebuild that takes about as long as the last one shows some 10 to 25 seconds late, and one that ends much earlier or later than that can show up to two minutes late. A rebuild is followed for a quarter of an hour; the end of a longer one shows at the panel's next ordinary reading. Some browsers slow down a page that is not in front; the tab's title and the notification can then come up to a minute late.

## The buttons, and the commands behind them

| Button | What it does | Commands |
|---|---|---|
| Get latest | Looks at GitHub and brings new changes of this branch to your Mac. The pull requests and rebuilds are read afresh as well | `git fetch --prune origin`, then `git merge --ff-only` |
| Check whole project | Lets Lean check every file, as GitHub does after each push | `lake build` |
| Save (above the file) | Writes your edits to the file | none |
| New file … (above the list of files) | Makes a new, empty Lean file or text file on your Mac and opens it. For a Lean file it offers to add the line that imports it to the folder's main file | none |
| Today's log (above the list of files) | Opens your log file for today, `log/DATE-name.md`, with the cursor at its end. Makes the file first if it is not there | none |
| Record my change | Records the chosen files on your Mac, with your name, the time and a message. Git calls this a commit | `git add`, then `git commit` |
| Send to GitHub | Copies your recorded changes to GitHub. Git calls this a push | `git push -u origin BRANCH` |
| Undo my edits | Puts chosen files back as last recorded | `git checkout HEAD -- FILE` |
| Review | Shows what there is to read before a branch goes into `main`: the statements that are new or changed, the proofs that are missing, the axioms, and every result of the project as Lean reads it | `lake build`, then `lake env lean` with a Lean program of the panel's own, which only lists |
| Branch | Switches branch, or starts a new one | `git checkout BRANCH`, `git checkout -b NEW` |
| Bring main into this branch (at the left under **On GitHub**, and in the Branch menu, when `main` holds changes that your branch lacks) | Brings the changes of `main`, as GitHub has them, into the branch you are on | `git fetch --prune origin`, then `git merge origin/main` |
| Merge into main … (on the page of a pull request) | After a window that shows what the panel knows and asks you to confirm: asks GitHub to merge the pull request | `curl` reads the pull requests and rebuilds afresh; then `curl -X PUT` to GitHub's address for merging that pull request, signed with your token; then `git fetch --prune origin` |
| Copy report for Claude | Copies a description of the state and of the last commands, for pasting into a chat | `git status`, `git --version`, `lake --version` |
| Copy this line for Claude (above the right column) | Copies the line the cursor is on, with what Lean says about it, for pasting into a chat | none |
| Fetch Mathlib (in the yellow band, only while Mathlib's compiled files are missing) | Fetches Mathlib's compiled files from Mathlib's server | `curl -I https://cache.mathlib.org/` to ask whether the server answers, then `lake exe cache get` |

A change of yours passes through four states: edited, saved, recorded, sent. The box "Your Mac" says how much is waiting in each.

If your Mac and GitHub have both recorded changes, **Get latest** offers to put yours after GitHub's (`git rebase`). If both changed the same lines, Git cannot do that by itself. The panel then withdraws the attempt (`git rebase --abort`) and leaves everything as it was.

## Working beside others

Several people, and Claude, each send branches to GitHub. Three things on the page are about that.

**Waiting on GitHub.** At the left, under **On GitHub**, the page lists every branch on GitHub whose changes `main` does not hold yet: the work that waits for a decision. For each it says how many changes it has, who made the last one and when, how GitHub's rebuild of it ended, and its pull request if it has one. Click a name to open that branch in the panel. Branches that are already in `main` are only counted. The list comes from Git itself and is as fresh as the last look at GitHub: **Get latest** looks, and the panel looks by itself every five minutes. The rebuild and the pull request come from GitHub's public information, which the panel reads more sparingly (see **How often the panel reads GitHub** below). A rebuild that was running when it was last read is shown with the age of that reading, for example "rebuild running 4 min ago".

**New on GitHub.** When someone else, a collaborator or Claude, sends a branch, adds changes to one, opens its pull request or changes what that asks, the branch's line in the list carries the mark **new** and a blue edge until you have looked at it on this Mac.

- **While the page is open**, the band says what arrived, and it is announced like the end of a wait: the two rising notes with **Sound: on**, and, when the page is not in front, the tab's title ("● New work on GitHub") and a notification with **Notifications: on**. What arrived while the panel was not running is said in the band when the page opens, without sound.
- **Looking at it** is any of these: a click on the branch's name, which opens the branch; a click on its pull request, which shows it on the panel's page; a click on the mark itself; **Get latest** while that branch is open.
- **Your own work is never marked**: a branch whose last change carries your name, as Git has it on this Mac, and a state of a branch that this Mac already holds.
- The first time the panel runs in a project on a Mac, everything that waits at that moment counts as looked at.
- The panel keeps its note of what you have looked at in the project's folder `.lake` on this Mac (among the Mac's temporary files, if the project has no such folder that Git leaves alone). So each Mac has its own marks, and so has each person.
- **How soon the word comes.** Git asks GitHub every five minutes. The panel also reads the pull requests and rebuilds (every two minutes when signed in, and whenever you come back to the page); when they name a change that Git has not brought yet, Git is asked at once.

**Bring main into this branch.** While you work on a branch, `main` can move on, because someone's pull request is merged. The page then says so under **On GitHub**: "main has 2 changes that this branch lacks", with the link **Bring them into this branch**. The Branch menu has the same entry, and **Get latest** mentions it. Use it when you want to build on what has arrived in `main`, or when GitHub's rebuild of your pull request fails after merging.

- The panel first shows the changes that would come, and asks.
- It then combines them with your branch on your Mac (`git merge`) and records the result as one more change of your branch, with your name. Nothing goes to GitHub until you press **Send to GitHub**. A branch without changes of its own simply moves up to where `main` stands.
- If `main` and your branch changed the same lines, Git cannot combine them by itself. The panel then withdraws the attempt (`git merge --abort`), leaves everything as it was, and names the file. Bringing the two together by hand is work for VS Code or for Claude.
- It refuses, and changes nothing, while you have changes that are not recorded, and while GitHub holds changes of your branch that your Mac lacks (press **Get latest** first).

Two people who each add lines at the end of the same file have changed the same place. So keep a log file of your own, by person or by session, and do not add to a shared one from two branches at once. **Today's log** opens or makes such a file; see "New files, and today's log".

**Two rebuilds of a pull request.** GitHub rebuilds every change that is sent, as it was sent. For a branch with a pull request it also rebuilds the project as it would be after merging into `main`. The box **GitHub's rebuild** reads "Passed" only when both passed, and the line below says which is meant: "alone and merged into main", or for example "merged into main it fails; alone it passed". Two limits. GitHub makes the merged rebuild when the pull request is opened and at each later **Send to GitHub**, not when `main` moves on afterwards. And when `main` and the branch changed the same lines, GitHub makes no merged rebuild at all; the pull request's page then says that the branch has conflicts.

**What Claude sends without asking is your decision.** The panel shows what a Claude session has sent: its branch with the mark **new**, and the first line of its pull request. Whether Claude sends without asking you each time is decided neither by the panel nor by any file. Each collaborator decides it, chat by chat, with one sentence in the chat:

```
Work under the agreement in CLAUDE.md.
```

- The file `CLAUDE.md`, at the top of the repository, lists what Claude then does without asking: it sends its work branches, opens pull requests, keeps its branches level with `main`, watches GitHub's rebuild, and more. Read the file before you give the sentence.
- Without the sentence, Claude asks before every push and every pull request.
- You can give it with an exception ("… without item 2.10"), and take it back ("Stop working under the agreement"). It holds in the chat where you wrote it; a new chat starts without it.
- With the sentence or without it, Claude never merges. A merge happens only at a collaborator's click: **Merge into main** on this page, or the button on GitHub's page.

## A pull request on the panel's page

A click on a pull request, in the box **Pull request** at the top or in the list under **On GitHub**, shows it in the place of the three columns, as the review is shown. **Back to the files** returns to them, **Read again** reads the pull request and GitHub's rebuilds afresh (use it while you wait for a rebuild to end), and **Open it on GitHub** leads to GitHub's own page for it.

The page shows, in this order:

- the branch, who opened the pull request, and when;
- **Asked of its readers**, when the pull request says what it asks (see below);
- **How things stand**: how GitHub's rebuild of the branch's present state ended, alone and as `main` would be after the merge; whether GitHub can merge the branch or the branch clashes with `main`; whether this Mac holds that state; and whether a review of exactly that state of the files was made on this Mac, with what it found;
- **What it says**: the description;
- **What was written under it**: the comments and the reviews (approved, asked for changes, commented), each with its author and time, the oldest first.

These texts come from GitHub and were written by whoever opened the pull request or commented on it. The page draws them as text, with the same small part of Markdown as Lean's descriptions: paragraphs, lists, code, emphasis, and links to addresses that begin with `https`. A table or a picture shows as its source text. The panel shows comments and does not write them; to comment, open the pull request on GitHub.

**What a pull request asks.** A pull request can say what it wants of its readers. Its description then begins with a line of this form:

```
Asked: approve the two statements; the proofs come next.
```

The panel shows that line, without Markdown's backticks, in the box **Pull request**, beside the branch under **On GitHub**, on the pull request's page, and in the window before a merge. It is the author's word and nothing more: the panel neither checks it nor acts on it. Without such a line the panel shows the facts it has, as before.

**Merge into main.** The button is at the top right of the pull request's page. It can be clicked only when all of this holds, and otherwise the page says which condition fails:

- the pull request is open, is not marked as a draft, and brings a branch of this repository into `main`;
- GitHub has rebuilt the branch's present state, and every rebuild of that state passed (where GitHub rebuilds pull requests as merged, that rebuild as well);
- GitHub does not report that the branch clashes with `main`;
- Git keeps a GitHub token on this Mac, and GitHub accepts it.

A click opens a window that repeats what the panel knows: the title, the branch and its state, what is asked, and the lines of **How things stand**. One of those lines says whether a review of that state was made on this Mac. A missing review does not stop the merge: whether you have read enough is your decision, and the window puts the fact in front of you.

- **Cancel** changes nothing, and neither does the Escape key. In this window the Return key presses **Cancel**, so that a merge cannot happen by a stray key.
- During the window's first second its button **Merge into main** is pale and does not answer. It never answers the second click of a double click. And if the click that opened the window lies on that button, it stays pale until you move the pointer. So a double click on the page's own **Merge into main …** opens the window and does no more, wherever the window comes to lie. This is so since version 0.10.1; see "A window's buttons wait a moment" below.
- **Merge into main** sends one request to GitHub, signed with your token. The request names the state that the page showed. If the branch has moved on GitHub since, GitHub refuses, and nothing is merged.
- GitHub makes the merge under your account, as its own button "Merge pull request" does. The panel then lets Git ask GitHub what is there, the band says what was merged, and the box **GitHub's rebuild** follows GitHub's rebuild of `main`. Open `main` and click **Get latest** to bring the merged state to your Mac.
- Rules that you set for `main` on GitHub's side, such as a required approval, are GitHub's to keep. Where GitHub reports that they hold a pull request back, **How things stand** says so. If you merge all the same, GitHub refuses, and the band gives GitHub's words.
- The panel cannot take a merge back.

**A window's buttons wait a moment.** The rule of the merge window holds for every window of the panel. A button that goes ahead with something, such as **Record**, **Put the chosen files back** or **Merge into main**, is pale during the window's first second and does not answer then, and it never answers the second click of a double click. If the click that opened the window lies on such a button, the button stays pale until the pointer has moved; its tooltip says so. **Cancel** and **Close** answer at once. The Return key works as before once the first second is over.

The reason is a fault of version 0.10. A window opens in the upper middle of the page. Where the page has very little room, its button can come to lie exactly under the button that opened it. That was so for **Merge into main** in a page about 800 to 900 wide and 400 to 440 high, in the browser's own units, with a band showing: a small window, or a larger one with the page much enlarged. A double click on the page's **Merge into main …** then opened the window and answered it with its second click, and the pull request was merged before anyone had seen the window. A test found this on 31 December 2026, after a merge at which it was not certain that the window had been seen.

While the page shows a pull request, the panel goes on reading GitHub's lists as always. When they show that the branch has moved on, or that the pull request is no longer open, the page says so at its top, and the button waits until you click **Read again**.

## The review: what to read before a merge

Lean checks that every proof proves its statement. It cannot check that a statement says what you meant, or that a definition defines the thing you had in mind. That reading is yours. **Review**, in the row of buttons, gathers what there is to read.

The panel first lets Lean check the whole project (`lake build`). Then it runs a small Lean program of its own, which lists what the project's files declare, as Lean holds it after the check. The review takes the place of the three columns. **Back to the files** returns to them, **Review again** makes the review afresh, and a click on a name in the review opens its file at that line.

The review has these parts, in this order.

- **The state of things.** Whether Lean's check passes, how many results are not finished, what the branch is compared with, whether your Mac and GitHub hold the same state of the branch, its pull request, GitHub's rebuild, and Lean's version. A line marked `!` or `✗` is one to read.
- **What this branch changes.** The branch is compared with `main` at the point where the branch left it. On `main` itself the heading is "What is changed on this Mac", and the files are compared with `main` as last recorded.
  - **New**, **Changed** and **Removed** results, each with its statement as Lean reads it: every hypothesis written out, including the variables that the file declares further up. For a changed statement the review shows it before and after, and the changed lines of the file.
  - A definition whose body changed is listed with its statement and, under it, every result whose statement rests on it. Those results come again under **Wording unchanged, resting on something changed**: no line of them was touched, and they may say something else now.
  - **Changed without a change of meaning**: results of which only the proof changed, by name. **Comments changed**: the comment above a result, before and after.
  - **Other changed lines in Lean files**: lines that belong to no single result, such as `import`, `variable`, `open`, `namespace` and `set_option`. **Other files**: the project's settings, GitHub's workflow, the panel, the log.
- **Proofs that are missing.** Every result with a `sorry`, and every result that rests on one, with the name of what it rests on.
- **Axioms.** Whether any result rests on more than Lean's three standard axioms (`propext`, `Classical.choice`, `Quot.sound`), and which.
- **Worth a look**, only when there is something: Lean files that no other file imports (the check does not read them), a line `#exit` (Lean stops reading there), definitions marked `unsafe` or `partial`, `opaque` declarations, results that rest on `native_decide`, worked examples that contain `sorry`, definitions that no worked example mentions, new `set_option` lines, new marks that tell Lean to run other code than a definition says (`implemented_by`, `extern`, `csimp`), changes to the project's settings or to GitHub's workflow.
- **By the paper's numbering**, only when a comment names a place in the paper: a table from the paper's numbers to the Lean names, in the paper's order.
- **Every result of the project**, file by file, each as Lean reads it, with its comment and its state, the place in the paper that its comment names, and the worked examples that mention it. Names that a file keeps to itself are marked `private`.

**Two habits that the review can show.** Lean cannot check that a Lean statement says what the paper says. Two habits in the Lean files give a reader something to hold on to.

- **The place in the paper.** In the comment above a result, write a line such as `Paper: Lemma 2.3`, with a capital P, at the start of a line or after a space. The review shows it beside the result and lists such results by the paper's numbering. The panel shows what the comment says. It cannot check that the number is the right one.
- **Worked examples.** A Lean `example` that computes a definition on a small case pins the definition to a value that can be compared with the paper:

  ```lean
  /-- The number of edges at a vertex.
  Paper: Definition 2.1 -/
  def degree (G : Graph) (v : G.V) : Nat := …

  example : degree triangle 0 = 2 := by decide
  ```

  Lean checks an example and then forgets it, so the panel cannot ask Lean for the examples. It finds them in the text of the files that Lean reads, and it ties an example to a result when the example's statement names that result: by its name (`degree`, `Graph.degree`), in Lean's dot notation (`G.degree`), or through a notation of the project that stands for it. Under each result the review lists the examples that mention it. **Worth a look** names the definitions that no example mentions and the examples that contain `sorry`; an example with `sorry` is accepted by Lean without a proof and is not counted among the missing proofs. This is a reading by name: a variable of the same name is left out, and a name from a library that ends like one of yours can be taken for yours.

**Exact, or by the text.** The comparison is exact when the panel has Lean's reading of both sides. Then a result counts as changed when Lean's own form of it differs, whether or not its lines were touched: a changed `variable` line or a changed notation further up shows in every statement it reaches. The panel keeps Lean's reading of a state each time a review is made with nothing unrecorded, in the folder `.lake/panel-review` of the project on this Mac (at most 30 readings). Git leaves the folder `.lake` alone, so the readings never reach GitHub. The reading of `main` is there if you clicked **Review** on `main` in that state. It is also there if the branch that was merged last was reviewed on this Mac as it was merged, and `main` had not moved on meanwhile: `main` then holds exactly the files that were reviewed. A good habit is to click **Review** on `main` after each merge. When the reading is not there, the review compares the text of the files instead and says so in **The state of things**, with the clicks that give the exact comparison. By the text alone the panel sees which lines changed. It cannot tell whether a statement whose lines are untouched still means the same.

**Copy the review as text**, above the review, puts the whole review on the clipboard as plain text, for your log, a pull request or a chat. The panel keeps no record of who read what.

What the review cannot do:

- It does not judge. It shows each statement as Lean reads it; whether that is the theorem you wanted is for you to say.
- It lists what Lean reads when it checks the whole project. A Lean file that no other file imports is named under **Worth a look** and not listed.
- It covers the branch as it stands on this Mac. If `main` has moved on since the branch left it, the review says so; what `main` holds after a merge is the two together, which the review covers only after **Bring main into this branch**.
- The exact comparison follows Lean's form, which includes the names of bound variables. A statement in which only such a name changed is listed as changed, with both forms to compare.
- When a branch changes the version of Lean or of a library, statements can mean something else although Lean's form of them is the same. The review names the changed settings files and cannot look further.
- The readings it keeps are on this Mac only. On another Mac the first comparison is by the text.
- It finds worked examples by name, in the text. It cannot say whether an example is a good test of its definition, or whether the place in the paper that a comment names is the right one.

## How often the panel reads GitHub

The panel learns about GitHub in two ways. Through Git: **Get latest**, **Send to GitHub**, and a look of its own every five minutes. That tells it which branches and changes are there. And from GitHub's own account of the repository, which the panel reads with `curl`: the pull requests and the results of GitHub's rebuilds.

GitHub counts how often that account is read.

- **Without a sign-in** it allows 60 readings an hour from one internet address, and everyone at the address shares them: two panels in one house or one hotel, strangers on the same network, the other customers of a VPN.
- **With a sign-in** it allows 5,000 an hour to each person, on whatever network.

### Signed readings

So the panel signs its readings with the GitHub token that Git already keeps for **Get latest** and **Send to GitHub** (on a Mac, in the keychain). Each time it reads, it asks Git for the token, hands it to GitHub with that reading, and forgets it. Nothing has to be set up.

- The token goes to `api.github.com` and nowhere else.
- It is never written to a file, never put on a command line, never shown on the page and never put into a report.
- Under **On GitHub** the first line says whether it works: "Pull requests and rebuilds: read 2 min ago, signed in." Rest the mouse on that line to see GitHub's count of the readings left.

The panel reads without a sign-in, and the same place says why,

- when Git keeps no token on this Mac yet (before the first **Send to GitHub**);
- when GitHub refuses the token, because it has expired, say. The panel does not offer that token a second time, and signs again as soon as Git keeps a new one.

With a sign-in the panel also shows a private repository's pull requests and rebuilds, if the token reaches that repository.

### When the panel reads

| When | Signed in | Not signed in |
|---|---|---|
| The panel starts | yes | yes |
| After **Get latest** | yes | yes, but not twice within 20 seconds unless something came |
| GitHub rebuilds the newest change of your branch | the rebuilds alone, every 10 seconds for three minutes, then every 30 | the rebuilds alone, after 10 seconds and then around the time the last rebuild took: two to five readings as a rule |
| You come back to the page from another tab or program | yes, unless it read within the last 10 seconds; and once more half a minute after a return from one of GitHub's pages | unless it read within the last minute (within the last 20 seconds after a click on one of the panel's links to GitHub's pages) |
| Git's look every five minutes finds a change on GitHub | yes | yes |
| You open a pull request on the panel's page | the pull requests and rebuilds, unless they were read within the last 20 seconds; then the pull request, its comments and its reviews (once more the pull request, if GitHub had not yet worked out whether it can merge) | three readings: the pull request, its comments, its reviews; when fewer than 15 are left, the comments and reviews are not read |
| You click **Read again** on that page | the pull requests and rebuilds, then the same three | the same five readings |
| You click **Merge into main** | the pull requests and rebuilds are read afresh, then the one request to merge is sent | a merge needs the sign-in |
| Of its own accord, while its page is shown | every two minutes | every ten minutes |

GitHub rebuilds the newest change of your branch after **Send to GitHub**; after you have opened a pull request, when it rebuilds the branch once more as it would be after merging; and when **Get latest** has brought a change that reached GitHub minutes ago, for example a pull request merged there. The panel follows such a rebuild until it has ended, for a quarter of an hour at most. A page that is not shown (another tab is in front, or the window is minimised) costs nothing of its own accord.

### When readings run short

This concerns readings without a sign-in; with one, 5,000 an hour are not used up by a panel.

- **When fewer than 15 are left**, the panel stops reading of its own accord and keeps the rest for **Get latest** and **Send to GitHub**. The page says so, and until when.
- **When none are left**, the page gives the time at which GitHub answers again. Until then the panel asks nothing, and the boxes show what was last seen ("#13, open when last seen"). When the time has come the panel looks by itself. Git is not affected: **Get latest** and **Send to GitHub** work as always.

Up to version 0.9 the panel read after every action, every five minutes, and every 15 seconds for four minutes after each Send, all without a sign-in. One Send cost 32 readings, and on 29 December 2026 one morning's trial used up the hour's 60. Version 0.9.1 made the unsigned readings sparing: one working session of seven minutes (start, a Send with its rebuild, a pull request opened with its rebuild, Get latest) took 42 readings in version 0.9 and 12 in 0.9.1, measured against a stand-in for GitHub. Version 0.9.2 signs them.

**Copy report for Claude** lists the panel's looks at GitHub with the time, the reason and the result of each, and says whether they were signed.

## A project that uses Mathlib

Mathlib comes as source text. Compiling it on your Mac would take hours, so the compiled files are fetched instead: about half a gigabyte to download, about 7 GB on the disk. Until they are there, a yellow band says so, Lean is told not to compile Mathlib itself, and **Check whole project** refuses.

Press **Fetch Mathlib** in that band. The band then shows what is going on (copying Mathlib's source, downloading with the number of files and per cent, unpacking), a bar and a clock. Lean is stopped meanwhile and starts again by itself. You can read and edit in the meantime; the other buttons wait.

- Before it begins, the panel asks Mathlib's server whether it answers. If not, it says so at once. Behind a firewall, allow the program `curl` to reach `cache.mathlib.org`, and `git` to reach `github.com`.
- The panel wants 9 GB free on the disk before it begins.
- **Quit** during a fetch asks first, then stops the fetch. What was downloaded is kept. The band then says that an earlier fetch did not finish; press **Fetch Mathlib** again and it goes on from there. The same holds when some files failed to arrive.
- The downloaded packages stay in the folder `.cache/mathlib` in your home folder (about half a gigabyte for each version of Mathlib). When they are there already, from an earlier fetch in this project or from another project with the same version of Mathlib, nothing is downloaded again: the fetch only unpacks them and takes about a minute or less.

## Reading a proof

Click a line of a proof. The right column shows what is known and what remains to be shown, before that line and after it. Lines that are new after the step are tinted.

- For a line that ends a statement with `:= by`, or a step of a `calc` chain proved with `by`, the panel shows what has to be shown after `:=`.
- For a step proved by a single formula there is no before and after, and the panel says so.

**Copy this line for Claude**, above that column, puts on the clipboard what a question about a line needs: the file and line, the lines of the result around it, what Lean knows before and after the line, Lean's messages about those lines, and whether the text is on GitHub yet or only on your Mac. Paste it into your chat and add your question. For a file that is not a Lean file it copies the lines alone.

## What a name means

Click on a word of a Lean file, or move the cursor there with the arrow keys. Under **At the cursor**, in the right column, the panel shows what Lean itself says about that place. A click on a result in the list at the left puts the cursor on that result's name, so its whole statement appears there, with the variables that the file declares further up.

- **A name**: a theorem, a definition or a hypothesis, from this project, from Lean or from Mathlib. The panel shows its statement, then the comment that its author wrote above it, then for a name from a library the file that states it, in Lean's words (for example "import Mathlib.Combinatorics.SimpleGraph.DegreeSum"). A long statement is set with one hypothesis to a line and the conclusion in bold; only the line breaks are the panel's.
- **A tactic or a keyword**, such as `apply`, `rw`, `calc` or `sorry`: Lean's description of it. A word inside a tactic, such as `only` in `simp only [h]`, shows the tactic it belongs to.
- **A symbol**, such as `⊗`, `∑` or `¬`: the expression it stands in and the type of that expression. Where Lean has a description of the notation, that follows.

This is the answer an editor shows when the mouse rests on a word, as VS Code does; the panel reads it at the cursor. Lean answers for the text as it stands in the editor, saved or not, so after typing the answer comes when Lean has read the new text.

Inside a comment and on an empty line the panel does not ask. For some other places, such as the word `theorem`, Lean has nothing to say, and the panel says so. The answer is shown as text; a link in it opens in another tab, and only an address that begins with `https`.

## New files, and today's log

**New file …**, above the list of files, asks for a folder and a name, for example `Preview/RightGroup.lean`. It makes the file on your Mac, empty, and opens it. While you type the name, the box says what would be made, or why the name will not do.

- The name ends in `.lean`, `.md` or `.txt`. Folders that are not there yet are made with it.
- **A Lean file.** Lean reads the place as the file's name: `Preview/RightGroup.lean` is `Preview.RightGroup`. So each folder and the name itself begin with a letter and hold only letters, digits, `_` and `'`.
- **The import line.** **Check whole project** and GitHub's rebuild read a Lean file only if another file imports it. Where the folder has a main file (`Preview.lean` for the folder `Preview`), the box offers to add the line `import Preview.RightGroup` there, below the imports it has. The offer is ticked. The band then names both files, and **Record my change** offers both.
- **Nothing is written over.** A name that is taken is refused, whatever its capitals (a Mac does not tell `Preview` from `preview`). So are a place that the project's file `.gitignore` tells Git to leave alone, the folder `panel`, a name that begins with a dot, and any place outside the project.
- The file is on your Mac only. It reaches GitHub like every other change, with **Record my change** and **Send to GitHub**.
- **A file made by mistake.** The panel does not delete files. Move the file to the Trash in the Finder. If a line was added to the main file, delete that line there, or put the main file back with **Undo my edits**.

**Today's log**, beside it, opens your log file for today with the cursor at its end. The file is `log/DATE-name.md`, for example `log/2026-12-29-larry.md`: the date, and the first word of the name that Git has for you, in small plain letters. If the file is not there yet, the panel makes it with the heading `# 2026-12-29, Larry` and says so in the band.

**One name in two branches.** Two branches that each make a file of the same name clash when both go into `main`, and Git cannot settle that by itself. With a log it happens easily: Claude writes the log of a session in one branch, and you begin today's log in another. So before it makes a file, the panel looks at the branches it knows, on your Mac and on GitHub as of its last look there.

- If one of them holds a file of that name, and the branch you are on does not have that branch's changes yet, **Today's log** makes nothing and names the branch. Open that branch from the Branch menu to add to its log.
- **New file …** shows the same caution in its box and leaves the choice to you.
- If it is your own branch that holds the file on GitHub, the panel says to click **Get latest** first.

The panel cannot know of a file that someone has made and not yet sent.

## Typing symbols

As in VS Code: type a backslash and a name. `\otimes` gives ⊗, `\to` and a space give →, `\<>` gives ⟨⟩. Tab completes a name. When the cursor is beside a symbol, the line above the file says how that symbol is typed. Only what you type is turned into a symbol: a pasted `\to` stays as it is.

## What the panel never does

- It never adds a change of yours to `main`. On `main`, **Record my change** asks for the name of a new branch, and **Send to GitHub** refuses. (**Bring main into this branch** goes the other way: it changes your branch, never `main`.)
- It never merges a pull request of its own accord. Since version 0.10 it asks GitHub to merge one when you click **Merge into main** on that pull request's page and confirm in the window that follows, and only a pull request that meets the conditions given under "A pull request on the panel's page". Since version 0.10.1 that window cannot be answered by the double click that opened it. Up to version 0.9.4 it never merged at all. The decision is yours and your collaborators', as before.
- On GitHub it changes two things, each at your click: **Send to GitHub** sends your branch, and **Merge into main** merges a pull request. Everything else it does there is reading. It writes no comment, opens and closes no pull request, and changes no setting.
- It never deletes a file or a branch.
- It makes a file only when you ask for one (**New file …**, **Today's log**), and it never writes over a file that is there. Its own notes are apart from that: they lie in the folder `.lake` of the project, which Git leaves alone (Lean's readings kept for the review, the note of which work on GitHub you have looked at, and a note while Mathlib is fetched). For a review it also writes its Lean program into a temporary folder outside the project and removes it afterwards.
- It never stores or shows your GitHub token, and never puts it on a command line, into a file or into a report. Git keeps it in the keychain, as before. Since version 0.9.2 the panel asks Git for it each time it reads GitHub's pull requests and rebuilds, hands it to GitHub (`api.github.com`, nowhere else) with that reading, and forgets it. Since version 0.10 it does the same with the one request that merges a pull request. Up to version 0.9.1 it never read the token at all.
- It listens only on this computer (address `127.0.0.1`), and each start makes a new key that the page must present.
- It changes things only through the commands in the table above and `git rebase`, and it withdraws a failed attempt with `git rebase --abort` or `git merge --abort`. To read the state it also runs Git's reading commands (`git status`, `git log`, `git diff`, `git show`, `git for-each-ref`, `git ls-files`, `git rev-parse`, `git rev-list`, `git merge-base`, `git symbolic-ref`, `git check-ignore`, `git cat-file`, `git config --get`), Lean's own server (`lake serve`), for a review `lake env lean` with its own listing program, `git credential fill` to ask Git for the token, and `curl` for GitHub's account of pull requests and rebuilds and for the text and comments of one pull request.

When Git is in a state the panel does not know (a half-finished merge, a conflict, no branch), every button refuses and the page says so. Press **Copy report for Claude** and paste the report into your chat.

## Limits of this version

- What Lean says about a name is shown for the place of the cursor (see "What a name means"). There is no completion of the names of theorems, and no jump to the place where a name is defined.
- Pull requests and rebuild results come from GitHub's public information, which the panel reads with the program `curl` from `api.github.com`. Git itself uses another address, `github.com`. A firewall can therefore let one through and stop the other: allow `curl` to reach `api.github.com`. For a private repository they are shown only with a sign-in whose token reaches the repository. Without a sign-in GitHub limits these readings to 60 an hour for each internet address (see **How often the panel reads GitHub**); on a network shared with many people the hour's readings can then be used up by others, and the panel can only wait.
- The panel cannot tell a complete set of Mathlib's compiled files from one that another program left half unpacked. It knows of a fetch that it began itself and that did not finish.
- Notifications depend on the browser and on macOS allowing them; the panel can only ask.
- The panel makes new files. It does not rename, move or delete files; do that in the Finder.
- A pull request's description and comments are drawn with a small part of Markdown; tables, pictures and task boxes show as their source text. The panel does not write comments, and it does not show the comments that GitHub attaches to single lines of a file.
- The mark **new** is kept for each Mac separately. It tells of work on GitHub; it cannot tell of a change that someone has made and not yet sent.
- The review keeps no record of what was read and by whom; it can only be copied as text. In a project that uses Mathlib the listing takes longer, because Lean has to load the library for it.
- Tested on Linux with Chrome and with Python 3.8, 3.9 and 3.13. Also with two projects that use Mathlib (Lean 4.35.0 and 4.37.0-rc2). On 20 December 2026 it ran on an Intel Mac with macOS Sonoma, in Firefox: reading, editing, Save, Record and Send. On 23 December 2026 it was started, from inside the project, on a Mac with an Apple chip. On 24 and 25 December 2026 it went through Save, Record and Send, and through a trial with a project that uses Mathlib, on that Mac and on a second Intel Mac (macOS Sonoma, Firefox). The signals for waits and Fetch Mathlib (version 0.6) were tested on Linux with Chrome, the fetch also against Mathlib's own server. On 26 December 2026 they were tried on the Mac with the Apple chip, in Firefox: Lean's waits, Fetch Mathlib and the tab's title. The signal for GitHub's rebuild has not been seen on a Mac yet. Version 0.7 (the sound, and corrections to the waits) and version 0.8 (the version on the page) were tested on Linux with Chrome; the sound was also heard on two Macs, in Firefox. Version 0.9 (the work that waits, bringing `main` into a branch, the two rebuilds, Copy this line for Claude) was tested on Linux with Chrome against a stand-in for GitHub. On 29 December 2026 it ran on a Mac: the work that waits and bringing `main` into a branch were seen there, and GitHub's limit was met. Version 0.9.1 (fewer readings of GitHub's public information, and GitHub's own time when none are left) was tested on Linux with Chrome against a stand-in that keeps GitHub's count. On 29 December 2026 it ran on a Mac with an Apple chip: a Send with its rebuild followed to the end, a pull request, and the report; GitHub's limit was not met with it. Version 0.9.2 (signed readings) was tested on Linux with a made-up token that Git kept in a file, against the stand-in. On 29 December 2026 it ran on the Mac with the Apple chip, in Firefox, with the token from the keychain: all 36 readings of twelve minutes were signed, GitHub counted 11 of them, and a Send, a pull request and a merge were each followed to the end of GitHub's rebuild. Version 0.9.3 (what Lean says at the cursor, new files, today's log) was tested on Linux with Chrome, the first also in a project that uses Mathlib (Lean 4.37.0-rc2); on 30 December 2026 it ran on the Mac with the Apple chip, in Firefox: the place at the cursor, a new file with its import line, today's log, and Record, Send, a pull request and a merge. Version 0.9.4 (the review) was tested on Linux with Chrome, with Lean 4.35.0 and, in a project that uses Mathlib, with Lean 4.37.0-rc2. On 30 December 2026 it ran on the Mac with the Apple chip, in Firefox and then in Safari (macOS 26): the page as a whole, both copy buttons, symbols typed by hand, the sound at the end of an eight-second wait, and a review of 7 results, for which Lean's listing took 4 seconds. The same day it ran on a third Mac (Intel, macOS Sonoma, Python 3.9), where the listing took 11 seconds. Two things were learned on that day and stand in this file: a wait shorter than five seconds ends without sound or mark, and pasted text is not turned into symbols. Version 0.10 (a pull request on the panel's page, what it asks, Merge, the mark for new work, and the paper's numbering and worked examples in the review) was tested on Linux with Chrome against a stand-in for GitHub that also merges, and with Lean 4.35.0. On 31 December 2026 it ran on the Mac with the Apple chip, in Firefox. A branch that Claude had sent was listed there with its pull request and with what that asked, and the branch was reviewed on that Mac. The pull request was then merged with **Merge into main**: the first merge that the panel asked of GitHub itself. GitHub made it under the account of the person who clicked, and had rebuilt `main` 34 seconds later. A notification from the panel reached the desktop of that Mac the same day, in Firefox, where none had on 26 December. That afternoon the panel's word of new work was seen on the same Mac, in Firefox, with the panel's page behind another window: the two rising notes, a notification, the tab's title, the band and the mark, about twenty seconds after a branch had been sent to GitHub. Version 0.10.1 (a window's buttons wait a moment) was tested on Linux with Chrome against the stand-in, at 3,073 sizes of the page from 700 by 400 to 2600 by 1440. Where the window's **Merge into main** lay under the page's own (6 sizes), a double click, repeated clicks and a later click without moving the pointer merged nothing, and a click after the pointer had moved merged. Version 0.10 had merged at a double click there. On the evening of 31 December 2026 the pull request that brought version 0.10.1 was merged on the Mac with the Apple chip, in Firefox, with **Merge into main**. Version 0.10 was still running there: one click brought the window, and the merge followed the click on the window's button. Version 0.10.1 was then started on that Mac, and in the window "Start a new branch" the button **Start the branch** was seen pale for its first second and then full blue. Version 0.10.1 has not been opened in Safari, and has not run on the two Intel Macs.

## For whoever maintains it

- `panel.py` is the whole program: Python 3.8 or later, standard library only.
- `page/` is the page. `page/editor.bundle.js` is built from `src/editor-entry.js`; see `src/README.md`.
- The rules for reading GitHub's public information are the numbers `GH_IDLE` and its neighbours in `panel.py`, above the class `GitHub`, and the methods `_gh_due` and `_gh_watched` of the class `App`. Their tests are the class `ReadingTests`.
- The token is handled in these places only: `GitHub._token` asks Git for it (with `git credential fill`, put as Git puts the question to itself: for `github.com`, with the project's path and, if the project's address names a person, for that person), `GitHub.refresh` and `GitHub.pull` hold it for the readings of one look, `App.merge_pull` holds it for the one request to merge, and `GitHub._get` and `GitHub.put_merge` hand it to `curl` on standard input. `GitHub.may_sign` decides where it may go. Of a token that GitHub refused, a one-way digest is kept in memory so that it is not offered again; nothing else of a token outlasts the look. Their tests are the class `SignedTests`, which uses a made-up token and makes Git forget every credential helper of the computer first.
- What Lean says at the cursor: `Lean.about` puts the question `textDocument/hover` to Lean's server for the open file and passes on Lean's answer, which is Markdown. The page (`runAbout`, `renderAbout`, `mdBlocks`, `mdInline` in `page/app.js`) draws the small part of Markdown that Lean uses, as text; it never gives a text to the browser to read as a page. `flowSignature` moves line breaks only. Their tests are `LeanTests.test_what_lean_says_about_a_place`, the class `AnswerTests` and `PageTests.test_what_lean_and_git_say_is_drawn_as_text`.
- The review: the class `Review`. `REVIEW_LEAN` is the Lean program that lists the project's own constants (it reads Lean's record of each file, `env.header.moduleData`, and prints one line of JSON for each constant); `Review.listing` runs it with `lake env lean` from a temporary folder and reads the lines, and `Review.shape` groups the constants into results by the place where they are written. A result's content is told by `own`: the kind, with a digest of Lean's form of the type and, for a definition, of the value, after the names that Lean invents for bound variables are taken out (`_HYGIENE`). `Review.compare` sets two listings side by side, or, without a kept listing of the base, the changed places of `git diff` against the names in the text. `Review.reach` follows what a statement rests on. Listings are kept by `Review.keep` under the hash of Git's tree, so the same files give the same name whatever the branch; in a project whose `.gitignore` does not cover `.lake` they go to the computer's folder for temporary files instead (`Review.keep_dir`). `REVIEW_FORMAT` goes into that name: raise it when the lines of the program change. The page draws the review in `renderReview` and `resultCard` of `page/app.js`, as text. Their tests are the classes `ReviewTextTests` (no Lean needed) and `ReviewLeanTests`.
- A pull request on the page: `GitHub._pr_record` keeps each open pull request with its description, and `GitHub.asked_of` reads the line `Asked:`. The description stays with the program; the state that the page asks for every few seconds carries only the short fields. `GitHub.pull` reads one pull request, its comments and its reviews, and `App.pull_page` adds how things stand. The page draws it in `renderPull` of `page/app.js`, through `mdBlocks` and `mdNodes`, as text.
- The merge: `App._merge_check` is the only judge of whether the panel may ask for one, and `App.merge_pull` asks it again at the moment of the click, after reading GitHub afresh, whatever the page showed. `GitHub.put_merge` sends the one request, with the state it is for (`sha`), so that GitHub refuses when the branch has moved. Nothing else in the program writes to GitHub's account of the repository. The page asks for a merge in one place, `mergeFlow`, after its window was answered. What a window's buttons wait for is in `openDialog` of `page/app.js`: `DIALOG_WAIT`, the class `notyet`, the click count of the event (`detail`), and the place of the click that opened the window (`lastPress`). The tests of `tests/test_panel.py` run no browser, so `PageTests` only holds those lines in place; the behaviour itself was tried in Chrome, as the last entry under "Limits of this version" says. Their tests are the class `PullTests`, whose stand-in for GitHub merges in a local repository. GitHub's documentation of this request (read on 31 December 2026, in a copy dated 30 October 2026) gives the answers 200, 403, 404, 405 (cannot be merged), 409 (the branch is not in the state named) and 422, and recommends a newer way of merging that answers later; the panel uses the one request described here.
- Word of new work: `App._arrivals` compares the branches that wait with the note of what was looked at (`App._seen_paths`, `mark_seen`) and marks a row `new`; the page announces it in `watchArrivals`. `App._gh_look` sets `_fetch_soon` when GitHub's lists name a change that Git does not hold. Their tests are the class `ArrivalTests`.
- The paper's numbering and the worked examples: `paper_of` reads the line `Paper:` of a comment, and `paper_key` puts such places in order. `worked_examples` finds the `example`s in a file's text (comments and strings blanked by `blank_comments`), and `Review.examples` ties each to the results that its statement names. `Review.example_flags` makes the two entries of "Worth a look". Their tests are the class `ReviewMeaningTests`.
- New files: `App.new_file_plan` holds every rule for a name and is the only judge; the box shows its words. `App.new_file` and `App.log_today` make a file with exclusive creation, so nothing is written over, and the import line goes where `App._with_import` puts it. `Git.elsewhere` finds the branches that hold a name and whose changes the open branch lacks. Their tests are the class `NewFileTests`.
- `tests/test_panel.py` runs the program against a stand-in for GitHub: `python3 panel/tests/test_panel.py`. The Lean tests need `lake` on the PATH. The tests of Fetch Mathlib use stand-ins for `lake` and `curl` and download nothing. The tests bring a small project of their own, the folder `tests/sample`: the worked example as it stood on 30 December 2026, with four short log files. They copy it for each test, so a change to the project's own Lean files does not change what the tests expect. Only the version of Lean is the project's (`lean-toolchain`), so that the tests run with the Lean that the project uses. Until 31 December 2026 the tests copied the project's own files, and seven of them failed when the worked example was changed that day.
- While it fetches Mathlib's compiled files the panel keeps a note, `.lake/panel-mathlib-fetch`, in the project. A note that is still there when no fetch runs means that a fetch was cut short. Whether Mathlib's files are there is judged by the folder `Mathlib` (or the file `Mathlib.olean`) under `.lake/packages/mathlib/.lake/build/lib`, not by that folder being non-empty: the fetching program is compiled into it first.

Third-party parts: the editor is CodeMirror 6 (MIT licence, by Marijn Haverbeke and others). The table of symbol abbreviations, `page/abbreviations.json`, comes from the Lean 4 extension for VS Code (package `@leanprover/unicode-input`, Apache-2.0 licence), and the typing rules follow that package. The licence texts are in `THIRD-PARTY-LICENSES.md`.
