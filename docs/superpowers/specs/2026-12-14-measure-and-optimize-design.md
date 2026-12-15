# Honest measurement and prompt optimization

Date: 2026-12-14. Status: approved by the owner on 2026-12-15. Covers steps 1 and 2 of the order
below. Request: [personal batteries handoff](2026-12-14-personal-batteries-handoff.md).

## Intent

Move as much work as possible from frontier models to the owner's own computers. There is more
work than a frontier budget covers, so every job a local model can do well keeps work moving.
llm-bench-local already benchmarks models. It now also finds, for each model and job, the prompt
that gets the most out of that model, and says whether the job can move.

Also approved on 2026-12-15, small enough to need no design: one run marker per run (so `status`
sees every run) and `llm-bench-local link on|off|status` for LM Link. Build plans:
[run markers and link control](../plans/2026-12-15-run-markers-and-link-control.md),
[honest measurement](../plans/2026-12-15-honest-measurement.md). The `optimize` plan is written after
step 1 lands, so it can name the real code.

## Order (agreed)

1. Honest measurement.
2. `optimize`.
3. Personal tests (separate design).
4. Shared leaderboard (separate design).

## Goals

- Never show a quality score without how much of the test set it rests on.
- Lose no finished answer when a run stops.
- Tune a prompt per model and job, using a frontier model through a subscription CLI (Claude first).
- Judge every tuned prompt on cases the frontier model never saw.
- End each job with a verdict another tool can read.

## Non-goals

- No routing or dispatch. llm-bench-local measures and tunes; something else decides.
- No fine-tuning. Only the wording sent to the model changes.
- No leaderboard, personal tests or agent hooks in these two steps.

## Anti-goals

- A higher score that comes from fitting the test cases rather than from a better prompt.
- A "local can do this" verdict from a handful of answers.
- Spending more frontier usage tuning a job than the job could save.

## Constraints

- One model loaded at a time on each machine.
- All HTTP stays in `client.py`. The frontier CLI is a subprocess, not an HTTP call.
- No hostnames, addresses or logins in tracked files or exported results.
- The default suite stays offline: tests fake the frontier CLI and the local server.
- Windows and Linux CI, as today.

## Approaches

| Question | Considered | Chosen |
|---|---|---|
| Frontier access | subscription CLI, or paid API key | **CLI** (owner): no per-token bill. It does count against plan limits |
| What a winning prompt belongs to | one model and job, or one job for all models | **Model and job** (owner). The shared prompt is where every model starts |
| Program layout | one tool with `run` and `optimize`, or two tools | **One tool**: same tests, same scoring |

## Step 1: honest measurement

Today `scored_coverage` is calculated and saved but shown in no report, case rows hold no reply
text, and rows are written only when a model finishes a whole battery.

- **Coverage beside quality** in the Markdown and HTML reports, for example `0.81 (24 of 70 scored)`.
  Below 80% the row is marked and the run prints a warning.
- **Save each case as it finishes**: reply text, whether it was cut off, scorer detail, token
  counts. `--resume` skips finished cases, not only finished batteries.
- **Replies are private.** They go only in the private run folder, never in `scorecards/`,
  `--share` output or anything exported.
- **Cut-off replies** are retried once with twice the budget, then left unscored and counted.

The other items in the handoff (judge after answering, `--deadline`, `release` after a killed run)
are not in this step.

## Step 2: `optimize`

    llm-bench-local optimize --battery recipes --target <name> --model <id> [--job scaling]

### Jobs, templates and cases

A **job** is one `dimension` of a battery. A **template** is the tunable wording, with
`{TASK}` (what this case asks) and `{INPUT}` (the material). Both must appear exactly once.
A tunable case supplies those two values. Batteries without them run as before and are not tunable.

The recipe generator already builds its prompts from a task, guidance, a reply format and the
recipe, so it can emit `{TASK}` and `{INPUT}` for each case. The starting template is shared by all
models. The existing raw and tight prompts are the first two candidates.

### Practice and held-back

Each job's cases are split about 60/40, fixed by a hash of the case id, so the split never moves
between runs. Twins stay on the same side.

- The frontier model sees **practice** cases only: inputs, replies and failed checks.
- A new prompt **wins** only if, on **held-back** cases, it passes at least two more than the
  current prompt and adds no critical failure.
- Held-back results are never sent to the frontier model.

### The loop

1. Run the current prompt on all the job's cases.
2. If it already meets the "local" bar, stop.
3. Send the practice failures to the frontier model and ask for up to two new templates.
4. Reject a template that lacks either placeholder or copies eight or more consecutive words from a
   practice input.
5. Score the rest on practice cases, then the best one on held-back cases.
6. Keep it if it wins. Stop after three rounds, or after a round with no winner.

Because held-back cases decide each round, they are used up to three times. The verdict records how
many rounds were run.

### Calling the frontier model

One adapter takes a request and returns JSON matching a schema. The first version builds `claude`
only (`claude -p`, no tools, no MCP servers, no saved session), run in an empty temporary folder.
Local model replies are untrusted text, so the frontier model gets **no tools** and its answer is
only ever used as a template string. Codex is left out for now: `codex exec` in read-only mode can
still read files, so a reply could talk it into copying them into a prompt. Add it once its tools
can be switched off.

Before the first call, the command prints what will be sent.
`--dry-run` writes the request to a file and calls nothing. If the CLI is missing, not signed in or
out of usage, finished results are kept and `--resume` continues later.

### Verdicts

On held-back cases, deterministic scorers only (judged cases are left out, so no second model loads):

| Verdict | Rule |
|---|---|
| `local` | at least 10 scored, 90% or more pass, no critical failure |
| `draft` (frontier checks it) | at least 10 scored, 60% or more pass |
| `frontier` | at least 10 scored, below 60% |
| `not-enough-cases` | fewer than 10 scored; the pass rate is still shown |

A critical failure (an allergen kept, an unsafe temperature) rules out `local`.

**The recipe battery is too small for a verdict today.** Its jobs have 5 to 14 deterministic cases,
so 2 to 6 are held back. Tuning works; verdicts will read `not-enough-cases` until each job has
about 25 cases. More cases are a separate piece of work.

### What is saved

In the settings folder, outside any repository: one file per model and job with the winning
template, the verdict, pass rates before and after, case counts, rounds, the model, context and
hardware label, the battery's version and the date. `optimize` also writes `verdicts.json` with the
same fields for a router to read (document it in `docs/scorecard-consumption.md`). No replies and no
hostnames. This is the file a later leaderboard would accept.

`run --tuned` uses saved templates and reports the result as a separate `tuned` arm, so plain
scores stay comparable across machines.

## Testing

- A fake frontier CLI and fake server cover the loop: a winner, no winner, a rejected template, a
  missing placeholder, a CLI failure in the middle, and resume.
- The split is the same on every run and every operating system.
- A held-back case's text never appears in a frontier request.
- Exported verdicts contain no reply text and pass the privacy guard.
- A run killed part-way keeps every finished case.

## Calls made here that the owner has not discussed

- The 90% and 60% bars, and 10 cases as the minimum.
- A winner needs two more held-back passes, to avoid chasing noise.
- Three rounds at most.
- `optimize` takes one model at a time.

## Left to the builder

File layout inside the package, the exact saved-file format, the wording of the request to the
frontier model, and how the report draws the before-and-after table.
