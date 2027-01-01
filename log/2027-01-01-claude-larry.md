# 2027-01-01, Claude with Larry: the Mathlib trial branch brought level with main, and a miscount found

**Asked.** Larry had brought the panel on his laptop to version 0.10.1 and
asked what else that Mac needs. Claude's answer: for the rehearsal nothing;
for the project itself, Mathlib's compiled files, which are best fetched
before the project begins. The branch `mathlib-trial` is the place to fetch
them, and it still carried panel 0.6.

**Decided.** Larry said yes to two things: that Claude bring the branch
`mathlib-trial` level with `main` on GitHub, and that it write the steps for
fetching Mathlib on the laptop.

**Done.**

- `main` was brought into `mathlib-trial` (change 2733ab2). Nothing clashed.
  The branch had stood 41 changes behind `main`. It now holds all of `main`,
  with panel 0.10.1, and on top of it what the trial adds: the requirement of
  Mathlib v4.35.0 in `lakefile.toml` and `lake-manifest.json`, and the library
  `Trial` with its one file. It stays unmerged and has no pull request.
- GitHub rebuilt the branch in 97 seconds. That is its third rebuild with
  Mathlib; the two of December took 105 and 98 seconds.
- The steps for the laptop, tried first (below).

**Checks.** Before the steps were written, Claude walked them in its
workspace with panel 0.10.1 in Chrome, with Lean 4.35.0 and a stand-in for
GitHub's lists, in three situations.

- A Mac that holds the branch from December. After the branch was opened,
  the box **GitHub** read "42 new changes for you", **Get latest** brought
  them, and the yellow band offered **Fetch Mathlib**. The fetch ran to its
  end in 2 minutes 54 seconds. Nothing was downloaded, because the
  workspace's own store already held the files of this Mathlib. The stages
  were "Asking whether Mathlib's server answers …", "Waiting for Lean to
  finish starting …", "Starting …", "Preparing …" and "Unpacking the files
  …". Lean then read `Trial/Degrees.lean` in 16 seconds: 2 results, 2
  complete. **Check whole project** passed in 6 seconds.
- A Mac that never opened the branch, with an empty store. The branch stood
  in the Branch list under "On GitHub only". The download showed 36 seconds
  after the click, as "Downloaded 1144 of 9031 files (12%)". At 37 percent
  Claude clicked **Quit**. The window "Mathlib is still being fetched" came,
  with its button **Quit and stop the fetch** pale for the first second.
  After the click the panel stopped, and no program of the fetch was left
  running. At the next start the yellow band read "An earlier fetch of
  Mathlib's compiled files did not finish. Press Fetch Mathlib to go on with
  it; what was downloaded then is kept."
- A Mac that has Mathlib already. No yellow band appeared. Lean was ready in
  7 seconds and read `Trial/Degrees.lean` in 8 seconds, and the whole project
  passed in 2 seconds. After a change to `main` and back to the branch there
  was still no yellow band: Mathlib's files stay where they are when the
  branch changes.

**Found.** When more than 30 changes arrive at once, **Get latest** says
"Brought 30 change(s) from GitHub to your Mac." whatever their number. The
panel counts the entries of a list that it cuts at 30 (`commits`, in
`panel/panel.py`). All the changes arrive; only the sentence is wrong. The
fault is as old as the sentence. It showed now because 42 changes came at
once. The panel is changed only at Larry's word, so nothing was changed.
Claude proposed to repair it at the next change to the panel, together with
the move of **Start a new branch …** to the top of the Branch list, which
Larry put off on 31 December. Not decided yet.

**On the laptop.** Larry walked the steps on his laptop, an Intel Mac, in
Firefox, and sent two pictures of the page.

- The laptop held the branch from December. **Get latest** said "Brought 30
  change(s) from GitHub to your Mac.", which is the miscount above.
- No yellow band appeared, and the box **Lean** read "Ready". Mathlib's
  compiled files were in the laptop's copy of the project already, from
  December. Nothing was fetched.
- The box **GitHub's rebuild** read "Passed" for change 2733ab2, "took 1 min
  37 s".
- **Check whole project** passed there at 08:11. On this branch the project's
  default targets are `Preview` and `Trial`, so the file that uses Mathlib
  was checked with the rest.
- Back on `main`, a yellow note over the file said that `Trial/Degrees.lean`
  is not among the files as they now stand on the Mac, and that the panel had
  opened `Preview/LeftGroup.lean` instead.
- At the step with the yellow band Larry wondered whether the panel that was
  still running on another of his Macs had a part in what he saw. It had
  none. A panel works only on the copy of the project on its own Mac, and two
  panels never talk to each other; each only reads GitHub.

**Went wrong.**

- The step with the yellow band named its exception last: if there is no
  yellow band, Mathlib is already here. Larry's screen did not fit the step's
  first sentence, and he asked. A step that has cases names them before the
  action.
- The last step did not mention the yellow note over the file. Claude's trial
  had passed through that state, and its record took down the two bands under
  the row of buttons but not the note, which stands in the middle column. A
  trial's record takes in the whole page, not only the places where a text is
  expected.
- In the morning Claude wrote that it did not know whether Mathlib had ever
  been fetched on the laptop, and advised fetching it. The panel's README
  records a trial with a project that uses Mathlib on that Mac, on 24 and 25
  December. Claude had not read that record before it answered. Before Claude
  says that something is not known, it reads what the repository records.

**Not checked.**

- The download to its end in one run. One run showed the download up to 37
  percent, another the unpacking and the end.
- Going on with a fetch that was stopped.
- What the panel says when a firewall keeps it from Mathlib's server.
- The fetch itself on a Mac with version 0.10.1: on the laptop there was
  nothing to fetch.

**Later the same day.** Larry asked whether the Claude app can reach the
project's files on the laptop as well. It can, through the Claude app on the
laptop itself. Claude proposed the arrangement that his Mac with the Apple
chip has had since December, and Larry set it up in a new chat on the laptop:

- a small, empty folder of Claude's own beside the project's folder, added to
  the chat in the Claude app with **+** and **Add folder**. Claude may write
  there;
- the project's folder for reading only, which the chat's Claude asks for and
  the person grants.

That chat's Claude then read the file `.git/HEAD` of the laptop's copy, named
the branch `main`, and changed nothing.

Why reading only: Claude's own copy of the project is in its workspace, and
its changes reach the collaborators through GitHub. On a collaborator's Mac
only the panel and Git change the project's folder. A Claude that ran Git's
commands in that folder through the app could leave lock files behind, and
those make Git's next command fail.

**Not checked, later.** Whether a chat that is tied to one Mac can be given a
second one. Each of the two Macs has a chat of its own.
