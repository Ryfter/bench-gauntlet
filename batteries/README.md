# Batteries — authoring guide

A **battery** is one capability's test suite: a `batteries/<capability>.yaml` file
plus its prompt/schema files under `cases/<capability>/`. `llm-bench-local run` loads
every `batteries/*.yaml`; a battery runs against a load profile only when the
profile's context >= the battery's `context_floor`.

## Schema

```yaml
capability: extract-json        # unique capability name (the scorecard groups by this)
context_floor: 4096             # profiles below this context skip this battery
cases:
  - id: invoice-01              # unique within the battery
    prompt_file: cases/extract-json/invoice-01.txt        # user prompt (relative to --prompts)
    scoring: json-schema        # see scorers below
    schema_file: cases/extract-json/invoice-01.schema.json   # json-schema only
  - id: messy-03
    prompt_file: cases/extract-json/messy-03.txt
    scoring: judge              # LLM-graded
    rubric: "Score 0-1: completeness and correctness, no invented fields."
weights: { quality: 1.0 }
```

## Scorers (deterministic preferred)

| `scoring` | needs | passes when |
|---|---|---|
| `exact` | `expect` | output equals `expect` (trimmed, fences stripped) |
| `regex` | `pattern` | `pattern` found in output |
| `json-schema` | `schema_file` | output parses and validates against the schema |
| `conventional-commit` | — | output is a valid Conventional Commits subject |
| `compilable-code` | — | output is a syntactically compilable code block |
| `code-exec` | `tests_file` | output, executed in a sandboxed subprocess, passes its hidden asserts |
| `recipe-checks` | `checks_file` | weighted fraction of recipe checks passed >= 0.8, no critical check failed |
| `judge` | `rubric` | a different-family judge model scores it >= 0.5 |

Prefer deterministic scorers; reserve `judge` for open-ended quality. A judge never
grades its own model family, and an unjudgeable case is recorded `unscored` (never
silently 0 — a scorecard must not overstate confidence).

### `code-exec`: execution-based code-gen scoring

`compilable-code` only checks that output parses — garbage that compiles scores 1.0.
`code-exec` checks **correctness**: the model's code is executed in an isolated
subprocess (fresh process, own process group, wall-clock timeout, scratch tempdir
cwd, minimal env — see `llm_bench_local/scoring/execute.py`) against a hidden,
maintainer-authored assert suite. Score is the fraction of hidden asserts passed;
`passed` requires all of them.

```yaml
- id: run-length-encode
  prompt_file: cases/code-gen/run-length-encode.txt
  scoring: code-exec
  tests_file: cases/code-gen/tests/run-length-encode.py   # optional: timeout_s (default 5.0)
```

The `tests_file` is a plain Python file defining `check(ns) -> list[bool]`, where
`ns` is the exec'd namespace of the candidate's code (so `ns.get("my_func")` looks
up whatever the prompt asked the model to define). Write it defensively: look up
symbols with `.get(...)` and wrap each per-case call in `try/except`, so a missing
function or wrong signature fails that assertion (score 0) instead of crashing the
whole suite (which would read as `unscored`, not a real 0). See any file under
`cases/code-gen/tests/` for the pattern — including a stateful class case
(`inventory-tracker.py`) and a multi-function case (`prime-pair.py`).

A bug in the hidden test file itself (not the candidate's fault) is recorded as
`unscored`, per the scoring-honesty invariant.

#### Failure modes

`code-exec` records *why* a case failed, not just that it did:

| `failure_mode` | meaning |
|---|---|
| `none` | scored 1.0 |
| `no_code_emitted` | the model returned prose, a refusal, or nothing |
| `syntax_error` | the source does not parse |
| `runtime_exception` | it raised while being exec'd |
| `wrong_answer` | it ran clean but some hidden asserts failed |
| `timeout` | exceeded the sandbox wall clock |
| `harness_error` | **our** bug — recorded `unscored`, never 0 |

This split matters more than the score. A model that emits no code at all has a
different problem from one that writes plausible code with an off-by-one, and
A router needs to tell them apart: scaffolding and atomisation help a
working-memory failure and do nothing for a capability gap (D-2026-06-30c).

## The code-gen difficulty ladder

The fleet is local models roughly 1B–30B. A battery where everything scores 1.0
is non-discriminative — that was the original `compilable-code` problem — but so
is one where everything scores 0.0. Making cases *harder* is only useful up to
the point where the scores still spread.

Every case carries a `tier`:

| tier | target | share |
|---|---|---|
| `T1` | baseline sanity; a competent 3B model should pass. Keeps the floor visible and catches broken plumbing. | ~15% |
| `T2` | moderate: two concepts combined, or one fiddly edge case. | ~35% |
| `T3` | hard: multi-step logic, interacting edge cases. **Does most of the discriminating.** | ~35% |
| `T4` | stretch: subtle invariants, ordering/precision traps. Most locals fail today — deliberate headroom so the battery does not saturate as models improve. | ~15% |

The scorecard reports per-tier as well as overall, because the *shape* of a
model's tier profile says more than its mean: passing T1–T2 and collapsing at T3
is a different animal from scoring evenly across all four.

## Case dimensions

Cases also carry a `dimension` — the capability axis being probed. The set is
adapted from current industry code benchmarks, because breadth is what keeps a
benchmark honest once any single axis saturates:

| dimension | probes | after |
|---|---|---|
| `adversarial-correctness` | edge cases behind an ordinary-looking spec | EvalPlus / HumanEval+ |
| `stdlib-api-use` | multi-clause specs over `re`, `itertools`, `collections`, `heapq`, … | BigCodeBench |
| `class-level-stateful` | interdependent methods, invariants across an operation sequence | ClassEval |
| `multi-function` | writing a helper *and* a caller that uses it correctly | — |
| `complexity-constrained` | correctness plus a stated complexity bound | EffiBench / BigO(Bench) |
| `bug-fix` | patching broken code without breaking untouched behaviour | SWE-bench, at function scale |
| `surface-constraints` | instruction-following isolated from algorithmic skill | DS-1000 |
| `robustness-contracts` | raising the *right* exception on invalid input | TREAT |
| `behavior-preserving-refactor` | reading existing code correctly | — |
| `test-authoring` | writing tests that actually catch a planted bug | — |
| `data-text-munging` | the everyday parsing work a harness would offload | — |

### Anti-contamination

HumanEval is saturated (96–98% at the frontier) largely because it leaked into
training data. The same trap applies locally: `fizzbuzz`, `palindrome` and
`binary-search` scored ~1.0 for every model here, measuring memorisation rather
than capability. Those cases have been retired.

New cases must not be memorised classics — no fizzbuzz, fibonacci, two-sum,
palindrome, binary search, anagram, reverse-a-string, bubble sort, factorial.
Either invent an original problem or take a familiar shape and add a precise
twist that a memorised answer gets **wrong**. The ingest validator rejects a
case whose id or prompt mentions a banned classic.

### Every case must prove itself

A case is only trustworthy if its asserts are both *satisfiable* and *sharp*.
Each one therefore ships with two maintainer-authored solutions under
`cases/code-gen/tests/reference/`:

- `<id>.ref.py` — correct; must score exactly **1.0**
- `<id>.wrong.py` — subtly wrong; must score **< 1.0**

`tests/test_case_validation.py` enforces both for every case in
`cases/code-gen/registry.json`, and also asserts no hidden-test line leaks into
the prompt. An unsatisfiable case would score every model 0.0 and a toothless
one would score every model 1.0 — both look like data and are actually noise, so
a broken case fails CI rather than quietly skewing a scorecard.

The `wrong` solution should fail *some* asserts, not all: partial credit is what
separates a nearly-right model from a hopeless one, so order assertions
easy → hard.

### Surface-form constraints

`llm_bench_local/scoring/constraints.py` checks declared constraints against the
candidate's AST (`no-imports`, `single-expression`, `must-use-generator`,
`no-sorted`, `no-loops`, `no-recursion`, `no-global-state`, …). Violations are
reported *separately* from correctness so "solved it but ignored the
instruction" is never conflated with "could not solve it".

### `recipe-checks`: deterministic scoring for recipe rewrites

The `recipes` battery asks a model to do one kitchen job on an invented recipe and
reply in a fixed Markdown shape. `llm_bench_local/scoring/recipe.py` reads the reply (one
recipe, an ingredient table, numbered steps, `## Notes` starting with
`Changes from the original:`) and runs the case's hidden checks file:

```yaml
checks:
  - {type: format}
  - {type: absent, terms: [soy sauce, flour], allow: [gluten-free soy sauce], critical: true}
  - {type: amount, terms: [flour], amount: 3.75, unit: cup, tolerance: 0.05}
  - {type: temperature, near: [internal, reads], min: 165, max: 180, critical: true}
  - {type: time, near: [bake], min: 25, max: 40}
  - {type: technique, terms: ["brown*"], with: [pork]}
  - {type: changes, mentions: [[stock, broth]]}
  - {type: only-ingredients, allowed: [flour, sugar, water]}
```

Check types: `format`, `present`, `absent`, `amount` (`amount`, `between` or
`accept:` a list of alternatives), `temperature`, `time` (both with `near`, `where`
and `mode: any|all`), `technique` (kept in the steps or listed in Notes; `notes_ok:
false` demands it stays), `changes`, `only-ingredients`. Every check takes `id`,
`weight`, `critical` and a `why` for readers.

- Score is the weighted fraction passed; a failed `critical` check forces 0.
  Passed means score >= 0.8 with no critical failure.
- Matching is forgiving about wording (word forms, `*` prefixes, unicode
  fractions, equivalent units, F or C) and strict about substance: a negated
  mention does not count ("do not add milk", "instead of milk", "milk-free"), and
  `allow` phrases are removed first, so "oat milk" need not be milk but "soy-free
  tamari" is still tamari.
- `qualified_by: [gluten-free]` on an `absent` check clears a term that carries the
  qualifier ("gluten-free all-purpose flour", "chili crisp (certified peanut-free)"),
  and a later step's short name for it. "soy sauce (or gluten-free tamari)" still
  counts. Label warnings ("many breads contain butter") never count. When you widen
  a safety check, add the safe wording and the nearest hazard to
  `tests/test_recipe_safety_wording.py`.
- `failure_mode`: `none`, `missed_checks`, `critical_failure`, `no_recipe`
  (truncated replies with no recipe become `unscored`), and `harness_error` when the
  checks file itself is broken, which is `unscored`, never 0. `detail` names the
  failed checks.

Cases are generated: never edit `batteries/recipes.yaml` or the files under
`cases/recipes/checks|reference` by hand. Edit `cases/recipes/source/<id>.yaml` and
run `python scripts/gen_recipes.py`. Each source holds the original recipe, the job,
a reference reply that must score exactly 1.0, edits that make a subtly wrong reply
scoring below 1.0, and the checks; `tests/test_recipe_battery.py` enforces all of
that, that the files match their sources, and that no check reaches a prompt.
Plain-language criteria per job: [cases/recipes/GRADING.md](../cases/recipes/GRADING.md).

**Paired prompt arms.** 20 deterministic cases also run under a tightly constrained
prompt (`cases/recipes/tight-prompt-template.txt`, arm `prompt_scaffolded`) with
identical checks. Twins share a `pair` id, so suites keep them together and the
scorecard's **Instruction styles** table compares them pair by pair within each job
(cases without a twin never enter that comparison).

## Special batteries (own commands, not `llm-bench-local run`)

These don't fit the per-case scoring flow, so each has a dedicated command that
fills its own scorecard section:

- **context-depth:** `llm-bench-local depth --target T --model M --max-context N` —
  needle-at-depth retrieval across context lengths, fills `context_depth[]`
  (`advertised` vs `effective_90pct`).
- **embed:** `llm-bench-local embed --target T --model M --corpus cases/embed/corpus.yaml` —
  retrieval recall@k over a small corpus, emits an `embed` cell. The corpus YAML
  has keys `corpus[]`, `queries[]`, and `relevant[]` (the index of each query's
  correct doc).

## Run sizes

`llm-bench-local run --suite quick|medium|full` (also on `orchestrate`). Default is `full`.

| Suite | Cases | What it holds | Use it for |
|---|---|---|---|
| `quick` | 27 | 8 deterministic batteries; no judge needed | a first look at a new model |
| `medium` | 103 | every battery, sampled; 24 code-gen, 12 recipes | comparing candidates |
| `full` | 289 | everything | the scorecard a router should trust |

Counts are per model, for the shipped batteries. Each smaller suite is a subset of
the next, sampled evenly across tiers and dimensions (`llm_bench_local/suites.py`), and
`prompt-lab` tasks keep all three wrappers. The scorecard records its suite;
scores from different suites are not directly comparable, and `--resume` refuses
to change suite. `--smoke` is different: 2 cases that only prove the endpoint works.

`recipes` takes no cases in `quick`, so quick scorecards stay comparable with older
ones. In `medium` it takes 12 of its 70 cases (all seven jobs, three tight-prompt
pairs, one judge case); `full` runs all 70 (50 recipes plus 20 tight twins).

Judge-scored cases (15 in `medium`, 33 in `full`) need a second model of a
different family on the same target; without one they are `unscored`.

## Themed runs

`llm-bench-local run --theme coding` runs one topic instead of every battery, and
combines with `--suite`.
Repeat `--theme` to union topics; `--model` still selects models. Default is `all`.

| Theme | Batteries |
|---|---|
| `coding` | code-gen, code-debug, code-transform |
| `summarization` | summarize-short, summarize-long, synthesize |
| `writing` | write-formal, write-personal, write-scientific |
| `structured` | classify, extract-json, commit-msg, ocr-repair |
| `reasoning` | reasoning |
| `instruction` | prompt-lab |
| `judging` | judge |
| `cooking` | recipes |
| `all` | every `batteries/*.yaml` |

`llm-bench-local themes` prints the same list. The scorecard names a champion per theme.

## Prompt lab (instruction-style deltas)

`batteries/prompt-lab.yaml` is eight tiny jobs (sentiment, routing, contact JSON,
amount, commit line, arithmetic, third-token, key=value) each run **three times**
with different wrappers and **identical scorers**:

| `arm` | Wrapper | What it tests |
|---|---|---|
| `raw` | Bare task | Can the model do the job with a normal ask? |
| `prompt_scaffolded` | Format lock ("Output ONLY …") | Does extra instruction help or hurt? |
| `few_shot` | One worked example, then the real item | Does a demonstration recover a missing pattern? |

`dimension` is the *task*, `arm` is the *wrapper*. The scorecard pairs them and
prints an **Instruction styles** table with a `read`:

- `scaffolding_recovers` — format lock or example lifted a weak raw score
- `over_prescriptive` — extra instruction **hurt** a model that already could do it (D-2026-06-30c)
- `not_offload_candidate` — raw was already on the floor and the wrapper did nothing
- `flat_already_capable` — raw was already high; wrapper was noise

The few-shot example is a *different* item than the scored one. Copying the
example fails (contact JSON uses `const` fields so Jonah Hale does not satisfy
Priya Raman). `Cell.quality` is still the mean — the delta never mutates it.

Regenerate the files with `python scripts/gen_prompt_jobs.py`.

## Seeded set

`llm-bench-local run` loads every `batteries/*.yaml`. The job mix:

| Battery | What it measures | Scoring |
|---|---|---|
| `code-gen` | Original Python specs, T1–T4 × 12 dimensions | `code-exec` |
| `code-debug` | Planted bugs | regex / parse |
| `code-transform` | Rewrite existing code (comprehension, `is None`, types, `enumerate`, …) | `code-exec` + regex |
| `classify` | One-word labels | exact |
| `extract-json` | Structured fields from messy text | json-schema |
| `commit-msg` | Conventional Commits subject | format |
| `reasoning` | Word problems | exact |
| `summarize-short` | One sentence / three bullets | judge |
| `summarize-long` | 5–7 sentences over a long note | judge |
| `synthesize` | Merge 2–3 sources; grounded numbers stay exact | exact + judge |
| `write-formal` / `write-personal` / `write-scientific` | Register and required facts | judge |
| `ocr-repair` | Garbled OCR → clean text | exact |
| `prompt-lab` | Same task, three instruction wrappers | exact / json-schema / conventional-commit |
| `recipes` | 50 invented recipes, seven kitchen jobs; 20 with a tight-prompt twin | `recipe-checks` / judge (fusion) |

Special commands (not `llm-bench-local run`): **context-depth**, **embed**.
