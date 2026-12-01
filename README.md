# session-routines

`resume-project`, `skill-picker`, `project-director`, `plan-admin`, `wrap-up` and `session-weight`: six skills for [Claude Code](https://claude.com/claude-code) that cover a session from open to close. They are independent skills — each works on its own — but they chain together on purpose, and this repo exists so a change to one does not drift out of sync with the others. `obsidian-project-sync`, the vault-sync step `wrap-up` can call, lives in its own repo, [obsidian-project-sync-skill](https://github.com/alex20-create/obsidian-project-sync-skill): it is useful on its own often enough that it did not belong bundled in here.

## How they chain

```
resume-project   -> opens a session, summarises where a project stands, asks what to work on today
skill-picker     -> takes that task, recommends which skills fit it and in what order
   ... the work happens ...
project-director -> when the work spans several sessions: opens each piece as its own session, checks it, keeps the status list
wrap-up          -> closes the session: memory, handoff, learnings, vault sync (obsidian-project-sync, installed separately)
```

`plan-admin` sits beside this chain rather than inside it: it plans the day and closes it out across several projects at once, and does not hand off to `skill-picker`. `session-weight` can be used at any point: it measures the open session and recommends continuing, splitting or closing it, without doing any of them.

## Which one to use

| | `resume-project` | `skill-picker` | `project-director` | `plan-admin` | `wrap-up` | `session-weight` |
|---|---|---|---|---|---|---|
| When | Opening a session on a project with history | Before any piece of work starts | Work that spans several sessions, phases or parallel lanes | Start of day, end of day, weekly review | Closing the chat or session | During a session that may have become heavy |
| Reads | Project manager, session log, git, vault, handoffs, chats, memory | The installed skill list | The project's `DIRECTING.md`, `STATUS.md`, briefs and log, and git | The project manager and project instructions | Session state across whatever is installed | The session's local transcript |
| Produces | A summary of where things stand, and a question: what to work on | A short list of skills and a model tier, waiting for confirmation | One session per piece, checked and archived; a status list; cuts proposed with numbers | Today's plan, a day close, or a weekly review | Updated memory, handoff, learnings and a vault sync | The session's figures and one recommendation; the user decides |
| Hands off to | `skill-picker`, with the chosen task | Nothing — waits for confirmation, then the work begins | A new director, with one opening line, when its own context fills | Nothing | `obsidian-project-sync`, among other steps (installed separately) | Nothing: it only points to the skills that close, direct or pick a model |

`project-director` starts, messages and archives other sessions, which only the Claude desktop app's Code tab can do today; without those tools it says so and gives you the opening lines to start sessions by hand. `session-weight` reads Claude Code's local transcripts, so it works only in Claude Code, and its script needs Python 3.10 or later.

## What is in the box

| Path | What it is |
|---|---|
| `resume-project/` | The skill and its evals |
| `resume-project-scripts/` | A script to build the evals' fixtures; not part of the installed skill |
| `skill-picker/` | The skill |
| `project-director/` | The skill, its templates for a directed project, and its evals |
| `plan-admin/` | The skill |
| `wrap-up/` | The skill |
| `wrap-up-hook/` | The `UserPromptSubmit` hook that nudges Claude to run `wrap-up` when the user is closing the chat; not part of the installed skill |
| `session-weight/` | The skill and its script, which also answers the hook and has a `week` command that measures the last days |
| `session-weight-hook/` | How to connect the `UserPromptSubmit` hook that warns about large sessions and long pauses, its settings with their default values, and the script's tests; not part of the installed skill. In the Claude desktop app (tested with Claude Code 2.1.330), the warning was not visible in the Normal transcript view, only in Verbose |

Each skill folder holds exactly what gets installed and packaged: `SKILL.md` plus whatever it references. The three `-scripts`/`-hook` folders are tooling for one skill each, kept out of its folder so building its `.skill` package never picks them up; `wrap-up-hook/settings.example.json` and `session-weight-hook/settings.example.json` show how to wire each hook into `~/.claude/settings.json`. The second one runs the script in the installed skill, so there is no separate hook file to copy. In its command, use the full path of a Python 3.10 or later, and keep `|| exit 0` at the end. Without that ending, a missing script makes Python exit with code 2, which Claude Code treats as "block this message". With it, the hook fails silently instead, so check the setup once: from a Claude Code session, run the same Python and script path with `report`, without `|| exit 0`.

## License

MIT, see [LICENSE](LICENSE).
