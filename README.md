This project was created to test an interaction with Claude.

## For a mathematician who works here with Claude

- `panel/README.md` describes the panel: one page in your browser that shows the state of the project and runs Git and Lean for you.
- `CLAUDE.md` is the standing set of instructions for a Claude session that works in this repository.
- `log/` holds one file per session: what was asked, what was done, and what went wrong.

**One decision is yours.** How much Claude does on GitHub without asking you each time is decided by you, chat by chat, with one sentence in the chat:

```
Work under the agreement in CLAUDE.md.
```

With it, in that chat, Claude sends its work branches, opens pull requests and does the other things that `CLAUDE.md` lists. Without it, Claude asks you before every push. You can give it with an exception ("… without item 2.10"), and you can take it back ("Stop working under the agreement"). With the sentence or without it, Claude never merges: what enters `main` is your decision each time.
