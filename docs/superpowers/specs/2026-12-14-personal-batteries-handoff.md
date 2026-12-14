# Handoff: benchmark the jobs a user actually does

Date: 2026-12-14. From: an agent session working in another of the owner's projects. Status: request
from the owner, not yet designed or approved in detail. Start by confirming the design with them.

This file is in a public repository. It holds no private data, and nothing captured under this
feature should ever be written here.

## Purpose (read this first)

Owner, 2026-12-14: the benchmark is meant to **test how a user's setup works in real-world use**, and to
grow into showing **how the local hardware can complete local tasks and take work off frontier
models**, so frontier models do what they do best and local models do what they are capable of.

So two things follow:

- **Measure the setup, not only the model**: this hardware, this server, these settings. Whether it
  fits in memory, load time, context that actually works, time per finished job, and failures that only
  show in use (cut-off answers, a second model loading).
- **Every job ends in a verdict**: *local can do this* (which model, which settings), *local can draft
  it, a frontier model checks*, or *keep on the frontier model*. State the evidence and how many cases it
  rests on. Never call a job local-ready from a handful of answers. Show what moving it would save.
  Where the user allows it, a frontier model's answer to the same case gives the bar to meet.

The verdicts should be written in a form another tool can read and act on
(see `docs/scorecard-consumption.md`). llm-bench-local measures; the router decides and dispatches.

## What the owner asked for

1. Any user can download llm-bench-local, **tell it what they do**, and have local models benchmarked on
   those abilities.
2. **Hooks into real work**: while an agent works for the user, the jobs it does can be captured as
   test cases, so the models are measured on the real thing.
3. The **generic battery stays**, for comparing models in a general way. Personal results sit beside
   it and never replace it.

## Proposed shape (change freely)

**Profile.** `llm-bench-local profile` asks what the user does and writes a list of jobs with weights
(for example: "turn a messy list into structured data", "fix a failing test", "summarise a thread").

**Test author (the heart of "tell it what you do").** A **strong model builds the tests** from that
profile: a frontier model, or a very powerful local one the user may not be able to run today. It is a
different role from the models being tested, and the user chooses it. For each job it works out what
material a real test needs, then gets it by any mix of:

- **finding** existing tests or public data that fit the job (check the licence, record the source);
- **making synthetic data**, with the answer and the checks built alongside it;
- **asking the user** for samples of their real work, in plain words, saying why each is needed.

Then it writes the cases, checks and wrong answers. The same rule applies (right passes, wrong
fails), and a person reviews them before they count. Mark each case with where it came from (found,
synthetic, user's own) and report them separately, since synthetic-only results are weaker evidence.

The author runs once to build a battery; the tests then run locally as often as wanted.

**Safeguards (owner agreed, 2026-12-14).**

1. **Samples stay with the user unless they consent**, per data, to send them to a remote model. Offer
   stripping private details, and **local stand-ins**: a local model reads the real sample and writes
   something similar but entirely synthetic, and only that goes to the frontier author. The user sees
   the stand-in before it is sent. A local rewrite can leak names or values, so also check it
   mechanically against the original (copied phrases, names, numbers) and hold it back on a match.
2. **Every case records where it came from** (found, synthetic, stand-in, user's own), and results are
   reported by source.
3. **The writer never judges.** The conversation or session that wrote a test does not grade it; a
   judge starts fresh, with only the task, the criteria and the answer. This always applies.

**Tribunal (owner would like it).** Where a case needs judgement, offer three independent judges, each
in a fresh context, preferably from different model families, none seeing the others' scores or which
model answered. Majority decides pass or fail, the median gives the score, and disagreement is shown
and flagged for a person. With one-model-at-a-time hardware, judges run one after another once all
answers are in. Deterministic checks still come first; judges are only for what those cannot decide.

**Personal battery.** Cases live outside any repository (for example `~/.llm-bench-local/personal/`), in the
same YAML shape as `batteries/`, so the runner, scorers and reports work unchanged. `--theme personal`
runs them.

**Capture, agent-agnostic.** A plain CLI that any agent or person can call:

    llm-bench-local case add --job <name> --prompt prompt.txt --good good.txt --bad bad.txt --check check.yaml

It accepts a case only if the good answer passes and the bad one fails (the existing rule that every
case must prove itself). A hook for a particular agent can come later and should only call this.

**Report.** Per job: best local model, pass rate, share of answers actually scored, time per answer.
Generic and personal results side by side.

**Privacy.** Captured work is private by default: never inside a git work tree, never in `--share`
output, never sent to a remote model unless the user turns that on.

## Example jobs seen in real work (invented data)

| Job | Prompt | Passes | Fails |
|---|---|---|---|
| Read a list with amounts after names | `Beans2 cup` / `Salt1 tsp` / `Rice1 lb`, "return JSON" | `2 cup Beans` ... all three | drops a line or keeps the amount in the name |
| Scale a batch | a recipe for 42 servings, "make it 6" | every amount about one seventh | any amount left unscaled |
| Say what was not in the source | ingredients only, "write it up" | says the steps were added | presents invented steps as the source's |
| Read a video description | title, ingredients, steps, hashtags | recipe without the hashtags and links | keeps them, or invents amounts |

Deterministic checks (`exact`, `regex`, `json-schema`, `recipe-checks`) cover these; prefer them to a judge.

## Changes needed, from a real overnight run on 2026-12-14

Seen with the recipe battery (`max_tokens: 2560`), 70 cases, over the network to one LM Studio box.

1. **Cut-off answers hide behind a healthy score.** 44 of 70 and 47 of 70 replies were truncated by the
   token budget (reasoning models), yet the summary showed quality 0.81 from about a third of the cases.
   Show coverage next to quality, warn loudly when it is low, and retry a truncated reply with a larger
   budget or let the budget be set per model. Every `-tight` case was truncated for one model, so the
   raw-against-tight comparison produced nothing. The two-case smoke run did not reveal any of this.
2. **The judge puts a second model in memory.** The owner's rule is one model loaded at a time. Offer
   "answer everything first, judge afterwards". The judged cases also ended with no score (cause not
   checked).
3. **An interrupted model leaves no results.** A run stopped after about 2 h 45 min had written no
   `cases.jsonl` for the model in progress. Persist each case as it finishes and make it resumable.
4. **A time limit option**, for example `--deadline 06:00`, so wrappers do not have to kill the process.
5. **`release` after a killed run** reported nothing to release while a model was still loaded. Seen
   once; the cause is not confirmed.

## Before changing code

`docs/superpowers/plans/2026-12-13-rename-to-llm-bench-local.md` moves the
package to `llm_bench_local`. Decide the order with the owner so the two pieces of work do not collide.

## Suggested order

1. Coverage and truncation (item 1), since every later result depends on it.
2. Per-case persistence (item 3).
3. Personal battery folder and `case add`.
4. Offload verdict per job, from the personal and generic results together.
5. Profile and the test author (find, synthesise, ask). This is the main way a new user gets tests,
   so the owner may want it moved ahead of capture.
6. Agent hooks.
