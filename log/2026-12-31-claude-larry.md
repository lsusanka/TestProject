# 2026-12-31, Claude with Larry: Claude's freedom on GitHub, panel 0.10, and a fault in the tests

**Decided.** Larry decided that Claude sends its work branches and opens pull
requests without asking each time, and takes on the housekeeping on GitHub,
the mathematics around a proof and the guarding of meaning, "with the
understanding that we might want to undo some of it later". The merge stays
with the collaborators. The versions of Lean and its libraries, the
repository's settings and the panel change only at their word. The file
`CLAUDE.md` holds this (pull request #22). Its permissions hold in a chat only
when the person there gives them, for example with the sentence "Work under
the agreement in CLAUDE.md."

**Asked.**

- Five additions to the panel: word of new work on GitHub, what a pull request
  asks, a pull request on the panel's page, a Merge button, and the paper's
  numbering and worked examples in the review.
- Instructions for a later chat's Claude that carry the decision.
- That the sentence stand in the instructions for people, as a decision of
  the collaborator.
- A repair of the panel's tests (below).

**Done.**

- Panel 0.10: pull request #21.
- `CLAUDE.md`: pull request #22.
- A trial change to the worked example, with a line `Paper:` in four comments
  and one worked example: pull request #23. Larry reviewed the branch on his
  Mac and merged it with the panel's **Merge into main**. It was the first
  merge that the panel asked of GitHub itself. GitHub made it under his
  account and had rebuilt `main` 34 seconds later.
- A second reading, rehearsed once: a Claude session that had not seen the
  change being made read pull request #23. What it found stands under that
  pull request.
- The two README files name the decision and record the trial: pull request
  #24.
- The panel's tests got a sample project of their own: pull request #25.

**Went wrong.**

- The trial change of pull request #23 made seven of the panel's 167 tests
  fail. Those tests copied the project's own files as their sample and
  expected the lines and counts of `Preview/LeftGroup.lean` as they were. The
  program was not at fault: with the file as it was, all 167 passed. The
  fault went unseen for about an hour. GitHub's rebuild builds the Lean files
  and does not run the panel's tests, and Claude had not run them on that
  branch, because the branch changed no file of the panel. Claude found it
  while checking documents against the panel. The tests now copy
  `panel/tests/sample`. A change to a file has to be followed by the tests of
  everything that reads the file.
- The same change added nine lines to the worked example. Every line number
  that the instructions for people quoted from it was wrong until they were
  corrected the same day.
- GitHub rebuilds a pull request "as merged" when it is opened and at each
  later push, not when `main` moves on. Pull request #22 waited while two
  others were merged, so its rebuild as merged was of an older `main`. It
  added one text file, and the rebuild of `main` after its merge passed.
- A window of VS Code shows one project folder. After a second Lean project
  had been made for another purpose, the window showed that one, and this
  project seemed to be gone. A new window and **Open Recent** brought it
  back.

**Checks.** The panel's 167 tests under Python 3.8, 3.9 and 3.13, with Lean
4.35.0, on the branch of pull request #25. The page of version 0.10 in Chrome
against a stand-in for GitHub: 68 checks. GitHub had rebuilt the project 70
times before that pull request, and every rebuild passed.

**Not checked.** On a Mac: the band, the sound and the notification for work
that arrives while the page is open. A merge from the panel by an invited
collaborator. Rules on `main` on GitHub's side. Whether a later chat finds
`CLAUDE.md` by itself and acts on the sentence as the file says.

**Later the same day.**

- The panel's word of new work was tried on a Mac, in Firefox, with the
  panel's page behind another window. Claude sent the branch of pull request
  #25. Git on the Mac learned of it about twenty seconds later, and all five
  signals came: two rising notes, a notification on the desktop, the tab's
  title, the band with what the pull request asks, and the mark on the branch
  in the left column. The first item under "Not checked" above is therefore
  checked, for a page that is not in front.
- Larry merged pull request #25 with the panel's **Merge into main**. GitHub
  then showed #24 as merged as well, because the branch of #25 was built on
  it. All 25 pull requests were merged, and GitHub's rebuild of `main`
  passed.
- The instructions for people were brought up to date a second time.

**Went wrong, later.**

- Claude's steps for the merge of #25 gave the band's ending for a Mac that
  is on `main`. The Mac had the branch open, the band ended otherwise, and
  the steps did not lead back to `main`. Where the page's words depend on the
  state, steps have to give each variant.
- After that merge it was not certain that the window "Merge this pull
  request into main?" had been seen. The panel keeps no note of the window,
  so its record could not say. Claude then looked for a way to merge without
  seeing it, and a test in Chrome found one. The window opens in the upper
  middle of the page. In a page with very little room, about 800 to 900 wide
  and 400 to 440 high with a band showing, the window's button **Merge into
  main** lay exactly under the page's own **Merge into main …**. A double
  click there opened the window and answered it: 7 times out of 7, against a
  stand-in for GitHub.
- That fault very probably played no part in the merge of #25. A picture of
  the page taken four minutes earlier shows it with about 1700 by 1200 of
  room, and at such a size the two buttons lie far apart: the second click of
  a double click falls beside the window and closes it. The merge then came
  from a click on the window's own button. It is a fault of version 0.10 all
  the same. A step that cannot be taken back must not be answered by the
  second half of a double click.

**Decided, later.** Larry gave his word for the repair, version 0.10.1 of the
panel (pull request #26). In every window of the panel, a button that goes
ahead with something waits for the window's first second, never answers the
second click of a double click, and, if the click that opened the window lies
on it, waits until the pointer has moved. **Cancel** and **Close** answer at
once.

**Checks, later.** Version 0.10 in Chrome against the stand-in: 3,077 sizes
of the page, from 700 by 400 to 2600 by 1440, without a band and with a short
and a long one, in two states of the Mac. The two buttons coincided at 7
sizes, all with the Mac on `main`. Version 0.10.1 the same way, at 3,073
sizes: at the 6 sizes where the buttons coincided, a double click, five
clicks 40 milliseconds apart, ten clicks 300 milliseconds apart and a second
click after 1.4 seconds without moving the pointer merged nothing, and a
click after the pointer had moved merged each time. At seven ordinary sizes,
168 double, triple and repeated clicks merged nothing in either version. A
click on the window's button 0.06 seconds after the window opened did
nothing, and the button answered from 1.02 seconds. A walk through the whole
page of 0.10.1 showed the same texts as with 0.10. The panel's 168 tests pass
with Python 3.8, 3.9 and 3.13.

**Not checked, later.** Version 0.10.1 on a Mac, and in Firefox or Safari.
The panel's word of new work with its page in front. The three other items
under "Not checked" above.

**Later still.**

- Larry merged pull request #26 with the panel's **Merge into main**, on a
  Mac that was on `main` and still ran version 0.10. One click brought the
  window, and the merge followed his click on the window's button. He then
  started version 0.10.1 there.
- On that Mac, in Firefox, the window "Start a new branch" of version 0.10.1
  showed its button **Start the branch** pale for about a second and then
  full blue. So the first item under "Not checked, later" is checked, except
  for Safari and for the two other Macs.
- The instructions for people were brought to version 0.10.1.

**Went wrong, later still.** It took three rounds of steps to see that pale
second, and the fault lay in Claude's steps.

- One step described what would appear after the next click. It was read, as
  a step is, as something to find at once, and it could not be found.
- Two names were too much alike: the entry **Start a new branch …** in the
  Branch list, and the button **Start the branch** in the window that the
  entry opens. Claude had warned against a click on the second, which made a
  click on the first look risky too.
- Claude had written the steps from the page's code and had not tried those
  clicks with version 0.10.1 first. It tried them after the second report.
- In a project with many branches the Branch list is long, and the entry
  **Start a new branch …** stands at its very end, out of sight until the
  list is scrolled.

A step holds one action and what follows it. Where two names are alike, a
step says where each one stands. And steps are tried before they are given.
