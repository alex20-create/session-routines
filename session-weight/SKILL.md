---
name: session-weight
description: "Measures how much context the current Claude Code session holds and recommends one option (continue, split the work or close the session) with the reason, leaving the decision to the user. Also gives guidance on keeping large outputs out of the context. Claude Code only, because it reads the session's local transcript. Use it whenever the user asks how heavy, long, big or expensive this session has become, whether to carry on here, open a new session, split the work or close, or how to spend fewer tokens in this session, and after a size or pause warning from its hook, even if they never name the skill. Triggers: \"is this session too long\", \"should I start a new session\", \"how much context is this using\", \"/session-weight\"; in Spanish \"¿cuánto pesa esta sesión?\", \"¿sigo aquí o abro otra sesión?\", \"¿conviene dividirla o cerrarla?\", \"esta sesión gasta mucho\". Not for how much of the plan's limit is left, for usage across all sessions, or for closing the session itself."
---

# Session weight

Each call to the model reads the session's whole context again, so a large
session makes even a short message expensive. Most of that cost is the
context, not the text of the replies. This skill measures the current session
and recommends what to do next. The user decides.

## Local map first

Before anything else, look for this skill's local map: a file of the user's
own, kept outside this skill's folder, that their `CLAUDE.md` files point to.
Read those files from disk rather than from the copy in context, which can
predate an edit. They either name the folder where local maps are kept, and
the map is `session-weight.md` in it, or carry a section named
`session-weight local map` that points to the file or, in an older setup,
holds the map itself. Read the file in full; if the pointer leads to no file,
say so and go on as with no map. It holds what only that user's setup knows,
for example:

- the Python command that runs the script;
- the path of the configuration file that the hook uses;
- the language and style of the reply.

Where the map says something, it overrides the defaults below. Where there is
no map, use the defaults and do not offer to write one unless the user asks
why a default does not suit them. If they do ask, the map is written as a
file, never as text inside a `CLAUDE.md`: in the folder their instructions
name for local maps, or one they pick, with one line in their user-level
`CLAUDE.md` naming that folder if none does yet.

## Measure the session

Run the script that comes with this skill. Replace `<python>` with the
command the map gives. With no map, use `python`, or `python3` where `python`
does not exist. Add `--config` only if the map gives a configuration path, so
that the report uses the same limits as the hook:

```
<python> -X utf8 "<this skill's folder>/scripts/session_weight.py" report [--config "<path>"]
```

It finds the session through the `CLAUDE_CODE_SESSION_ID` variable, uses no
network and prints no message text. Inside a subagent, that variable names the
main session, not the subagent. If you are a subagent, do not run it: say that
you cannot measure yourself and that the main session has to run this skill.

It prints:

| Field | Meaning |
|---|---|
| `tokens` | Context size at the last reply |
| `size_limit`, `pause_minutes` | The limits in use |
| `recent_gap_minutes` | Longest gap between one reply and the next, looking only at the last 10 replies |
| `compactions` | Times the session has been compacted |
| `waiting` | True when there has been no reply since the last compaction |
| `calls`, `models` | Replies so far, and how many came from each model over the whole session. It does not show which model is in use now |
| `largest_results` | Up to five tool results with the most text, as the tool's name and number of characters, over the whole session. Images are not counted, and results from before a compaction may no longer be in the context |

If it prints `{"error": "session not identified"}` or fails in any other way,
tell the user that the session could not be identified or measured, and stop
there. Do not pass another session's ID or measure the newest file instead:
figures from a different session would lead to the wrong decision.

## Recommend one option

Give the size next to its limit, any other figure that affects the decision,
and then one recommendation with its reason. A few lines are enough. Choose by
what comes next, because size alone is not a reason to close:

- **Continue** if the current task still needs what is in this context.
  Rebuilding that context elsewhere can cost more than staying.
- **Split** if the next piece of work can start from a short brief. Say what
  that brief would need to carry.
- **Close** if the work here is finished.

If you cannot tell what comes next, ask in one line and recommend after the
answer.

Never open, close or compact a session from this skill, even when the
recommendation is clear. The user decides and acts, or asks for the skill
that does it.

Add each of these points only when it applies. Leave out any that does not,
even to say that all is well: no "no long pause", "no compactions" or "no
large results". Those lines add nothing to the decision, and a short gap does
not make closing here cheap.

- **After a pause.** If `recent_gap_minutes` is over `pause_minutes`, say
  that a closing routine in this session loads its context again, so closing
  now is not free. Say also that a long tool run can cause the gap, so it
  does not prove that there was a pause.
- **After a compaction.** If `waiting` is true, say that the size is from
  before the compaction, and that the new size will be known after the next
  reply.
- **Large results.** If `largest_results` has results of 10,000 characters or
  more, name their tools and sizes. The report shows neither what they
  contained nor the total, so never guess those. Say which part of the
  guidance below would have helped only when this conversation shows what
  the result was.

Never turn these figures into a share of the plan's limit. The script cannot
see that limit, and tokens do not convert to it directly.

## Leave the rest to other skills

Check the descriptions of the installed skills, and leave these to the ones
that cover them. The names are those of the skills published with this one:

- closing the session (for example, `wrap-up`);
- projects directed across several sessions (for example,
  `project-director`);
- choosing a model (for example, `skill-picker`).

About the model, only point out one that looks too high for the work, and
only when you know that it is the one in use now: the user may have changed it
during the session. Do the same for the effort level, but only when the user
or the session states it. The report shows neither, so never guess them.

## Keep large outputs out of the context

Everything a tool prints stays in the context and is read again on every
later call. For the rest of the session:

- Read only the parts of a file that are needed. Find the place first, then
  read that range.
- Filter before printing: select the lines, columns or fields that answer the
  question, or print a count.
- Save long logs and other long output to a file, then read only what you
  need from it.
- Do not read something again without a reason, such as a change to it since
  the last time.

The same applies to your own text:

- Do not narrate every step. Say what changes the picture: a result, a
  problem or a decision.
- From a log, show only the line that decides the matter. If that line is not
  enough to act on, add what is missing.
- However short the text, keep negations and numbers exact. Losing a "not" or
  rounding a limit changes what it means.
