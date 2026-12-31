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
