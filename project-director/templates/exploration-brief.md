<!--
For a piece whose result is a finding, a comparison, a shortlist or a verdict.
A piece that builds or changes something, or checks one fixed target (a security
audit of a pinned version, a test run), uses brief.md instead. The shared rules
at the top of the plan file hold for both.

- «Limits» says who set each one. Only the user's limits, and the project's
  safety and access rules, are fixed. One a session proposed is tested.
- Set the effort in «Follow leads» in things that can be counted, never hours,
  and say who set it, as in «Limits».
- Any collection among the sources (a library, a plugin pack, a list) gets a
  full inventory before anything in it is chosen.

Replace the example and delete this comment.
-->

## R2 Form components for the checkout

**Model.** The middle tier.

**Resources.** None.

**Question.** Which form components, from which library, should the checkout use? What do the libraries offer that the question leaves out?

**Limits.**
- Read-only: nothing is installed or run · set by the user 2026-03-12
- Free to use · set by the user 2026-03-12
- Only the date picker and the address field are worth comparing · proposed by R1, which read names only, see `docs/research/R1.md` · to test

**Starting points.**
- The shared rules at the top of this file and this brief.
- The sources: libraries A and B, whole.
- What the project already has: `src/components/`.

**Follow leads.** Read whatever bears on the question, named here or not, inside «Limits». Effort: up to 20 full reads, proposed by the planner; the inventory does not count. At that number, or when a lead needs a fixed limit changed, write what is left in «Worth widening» and ask the user before going further. If the user does not widen it, report with what you have.

**Deliver.** `docs/research/R2.md`, in this order:
1. **Summary.** Five lines at most: the answer, and for each collection how many parts were proposed, ruled out and not judged.
2. **Findings.** Each claim with its URL or path and the date observed. A claim that something overlaps names what was read on each side.
3. **Coverage.** How the parts of each collection were counted, and one row for every part, filled in before any is chosen:

   | Part | Read | Result | Reason |
   |---|---|---|---|
   | A / date picker | full | proposed | works by keyboard, free |
   | A / address field | description | ruled out | needs a paid service |
   | B / stepper | name | not judged | effort used up |

   «Read» is `name`; `description` (its own summary line); `partial` (an opening, or some of its files); or `full` (everything that says what the part does and how, start to finish). Each part is read on its own: its collection's README is not a read of it. «Result» is `proposed` (after a full read), `ruled out` (after at least the description) or `not judged`. A single-item source is one row.
4. **Not looked at.** Sources and leads seen and not opened, and why.
5. **Worth widening.** Each limit or scope worth changing: what it would add, how many more full reads it needs, and who set it.
6. **Not verified.**

**Acceptance check.**
1. Each collection's «Coverage» rows match its count of parts.
2. Every `proposed` row reads `full`; every `ruled out` row reads at least `description` and gives a reason.
3. Every claim carries its URL or path and the date observed.
4. The user's, after seeing the summary, the ruled-out and not-judged parts, and «Worth widening»: does this cover what you have to decide, and do you accept what it leaves out?

**Close-out.** Commit `docs/research/R2.md` by path. The report stays in that file. A hand-over note, if `BLOCKED`, in `docs/notes/R2.md`.

**Report.** The first lines of the last message: `DONE` or `BLOCKED`; the summary; lines 1 to 3 as pass or fail; the ruled-out and not-judged parts, grouped by reason, with the path to «Coverage»; «Worth widening»; anything not verified; line 4, or the user's answer to it in their words.
