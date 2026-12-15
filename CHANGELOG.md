# Changelog

## Unreleased

### Added
- **Honest measurement.** Every finished case is saved to the run's private `cases.jsonl` the
  moment it finishes, with the model's reply, token counts and timing, and `--resume` continues
  at the next case instead of the next cell. A cut-off reply is asked once more with twice the
  token budget before it is left unscored. Reports show how many cases a quality rests on
  (`0.81 (24 of 70 scored)`) and the run warns below 80%. Replies never reach `scorecards/`,
  `--share` output or any report.
- **`llm-bench-local link on|off|status`** for LM Link. `off` refuses while a run is going
  unless you add `--force`. `release` takes an optional run id.

### Fixed
- **`status` showed idle while another run was going.** Each run now has its own marker in the
  private run root, so `status`, `release` and the lamp see every run, whichever folder it was
  started from. Markers written by older versions are not read.
- **`recipe-checks` reported safety failures that were not real.** It now reads
  "gluten-free all-purpose flour", "chili crisp (certified peanut-free)", "buy labelled
  dairy-free", label warnings ("many breads contain butter"), a later step's short name for
  an ingredient listed in its safe form, "flax egg", and more wordings of a doneness
  temperature. New `qualified_by` key on `absent` checks. **Earlier dietary, chicken and pork
  results from this scorer are too harsh and should not be compared with new ones.**

### Recipe battery
- **`recipes`**: 50 invented recipes, each given one kitchen job: method conversion (14, across
  slow cooker, pressure cooker, air fryer, grill, oven, stovetop, sous vide), scaling (8),
  substitution (8), cupboard (5), altitude (5), dietary (5) and fusion (5). Prompts use the
  recipe app's reply format. Theme `cooking` (aliases `recipes`, `recipe`, `kitchen`).
- **`recipe-checks`** scorer (`gauntlet/scoring/recipe.py`): the weighted fraction of a small
  per-case checks file. A failed `critical` check (food safety, allergen, forbidden ingredient)
  forces 0; passed means >= 0.8 with no critical failure. Negation-aware ingredient matching,
  amounts in any equivalent unit, F or C. Failure modes `missed_checks`, `critical_failure`,
  `no_recipe` and `harness_error`; a broken checks file is `unscored`. Fusion is judge-scored.
- Every deterministic case has a reference reply scoring exactly 1.0 and a subtly wrong one
  scoring below it, generated from `cases/recipes/source/` by `scripts/gen_recipes.py` and
  enforced by `tests/test_recipe_battery.py`, which also proves no check reaches a prompt.
  Grading criteria per job: `cases/recipes/GRADING.md`.
- **Tight-prompt twins**: 20 cases also run under a constrained prompt for small models
  (`cases/recipes/tight-prompt-template.txt`, arm `prompt_scaffolded`) with identical checks.
  New optional `pair` field on cases and results: suites keep twins together, and instruction
  deltas compare them pair by pair instead of across a whole dimension.
- Suite sizes: quick 27 (unchanged; recipes takes none), medium 103 (12 recipe cases), full 289
  (all 70 recipe cases). Judge cases: 15 in medium, 33 in full.
- The runner's prompt-leak guard now covers `recipe-checks` checks files as well as code-exec
  hidden tests.

## v0.8.0 — 2026-12-14

### bench-gauntlet is now llm-bench-local
- Command `llm-bench-local`, package `llm_bench_local`, variables `LLM_BENCH_LOCAL_*`.
- Still working: the `gauntlet` command, `GAUNTLET_*` variables, settings in the old `gauntlet/`
  folder, and `--resume` of runs saved under the old name (they continue where they are).
- `--suite gauntlet` means the full run.
- Breaking: `python -m gauntlet…` and `import gauntlet` no longer work.
- Unchanged: the `gauntlet_version` scorecard field.

## v0.7.0 — 2026-12-13

### Timing and Windows
- Requests are timed with `perf_counter`, so fast replies on Windows no longer measure as zero
  seconds. CI runs on Windows as well as Linux.

### One model per machine
- A run with LM Studio targets is refused while LM Link is connected to another machine: a model
  could load there, and the model list does not say which machine holds what.
- Fix: Ollama models were loaded with LM Studio's `lms`, which fails, so every Ollama cell in a
  default run was recorded as a load failure. Ollama now loads on first request.
- Fix: `orchestrate` ran two servers on one GPU at the same time; they now take turns.
- Remote LM Studio is loaded and unloaded over its own API, on that machine only. Before this,
  `lms` acted on the controlling computer. A remote server without `enrich:` is left alone.
- Ollama models are stopped after their batteries, and cleared before a run.
- `busy: true` is re-read before each model loads.

### Run sizes
- `gauntlet run --suite quick|medium|full` (27 / 91 / 219 cases per model; default `full`), also on
  `orchestrate`. Smaller suites are subsets of larger ones. `RunMeta.suite` records the size and the
  report prints it; `--resume` refuses a different size.
- `--share` numbers private model names (`<redacted 1>`) in roll-up sections so they are never merged.
- Tests can no longer write into the real run directory.
- The work from branch `WT-bg-toc-wire` below is now on `master`, except its `gauntlet dashboard`
  command: `gauntlet report --html` already does that job.

### Readable scorecard (at a glance)
- Markdown report opens with per-model bars for **quality, finishes, completeness, speed, errors**, a plain-English legend (missing ≠ 0), and rankings when two or more models ran. Detail tables stay below.

### Themed benchmark suites
- **`gauntlet run --theme coding`** (repeatable; aliases `code`, `write`, `summarize`, …). Default is `all`. `--model` still picks models. Unknown theme exits 1. `gauntlet themes` lists suites.
- Scorecard **Theme champions** table plus per-theme sections. Champion is mean quality across that suite's cells; unscored cells are skipped. `RunMeta.themes` records what was asked.

### Prompt lab + job batteries
- **`prompt-lab`** — 8 tasks × 3 instruction wrappers (`raw` / `prompt_scaffolded` / `few_shot`), identical scorers. Scorecard grows `Case.arm`, `quality_by_arm`, and `instruction_deltas` with reads `scaffolding_recovers` / `over_prescriptive` / `not_offload_candidate` / `flat_already_capable`. Markdown section **Instruction styles**. Deltas never mutate `Cell.quality`.
- **New jobs:** `summarize-long` (6), `synthesize` (5), `write-formal` / `write-personal` / `write-scientific` (4 each), `code-transform` (10, hidden tests have teeth), `ocr-repair` (8). All original prompts; no IPs.
- Few-shot examples are a different item than the scored one (contact `const` schema rejects copying the example).

### Discriminative scoring v2, item 5 (partial): ToC planner opt-in
- **`gauntlet/toc_adapter.py`** — maps `Box` → `TocBox` and `PlannedCell` → `TocCell` (`capability` → `battery`), then `plan_placement` back to `SequencePlan`/`LoadGroup`. Cells keep configured-box affinity so a model is not sent to a target that does not host it.
- **`--planner toc`** on `gauntlet run` — opt-in ToC placement. Default remains `sequencer`. Unknown planner values exit 1. Repeatable `--critical-model` marks ToC critical-path ids; otherwise `code-gen` at the run's highest context is critical.
- Adapter tests + `execute_plan` smoke with two mock boxes (busy deferral, tight co-pack). No live inference. `Cell.quality` is not mutated.

- `--share` no longer redacts plain model ids such as `llama-3.2-1b`; names that are
  not clearly models are still redacted.

- CI runs ruff and mypy; `httpx` imports outside the listed modules fail lint.

- Judge same-family exclusion now ignores publisher, version, size and role in model ids,
  so fewer models qualify to judge each other; `compilable-code` rejects empty output.
- Baton is archived: removed `BATON.md`, renamed `docs/baton-consumption.md` to
  `docs/scorecard-consumption.md`, and reworded current docs and comments.
- Config loading rejects duplicate box ids and target names; `orchestrate()` without a
  progress callback now raises a target's failure instead of dropping it.

### Offline HTML report, cost calculator, and smoke runs
- `gauntlet report --html` / `--html-out` — self-contained interactive HTML (no CDN) with per-capability hardware winners and a monthly local-vs-cloud cost calculator; `--compare` overrides frontier tiers; leak guard covers HTML.
  `--share` redacts HTML the same way as JSON, frontier baseline cells are left out, and
  rows with no measured tok/s claim no savings.
- `gauntlet run --smoke` — runs one case each on fast batteries (`commit-msg`, `extract-json`) for quick endpoint verification.

### Post-v0.6.0 additions — session 1

### Discriminative scoring v2, item 1: execution-based code-gen scorer
- **`code-exec` scoring method** — runs generated code in an isolated subprocess
  (fresh process, own process group, wall-clock timeout, scratch tempdir cwd, minimal
  env) against a hidden, maintainer-authored assert suite; scores functional
  correctness (fraction of hidden asserts passed) instead of `compilable-code`'s
  syntax-only check. `compilable-code` stays available for backward compat; scorer is
  selectable per case via `tests_file`.
- **6 new `code-gen` cases** (`run-length-encode`, `matrix-transpose`, `safe-divide`,
  `factorial-strict`, `inventory-tracker`, `prime-pair`) covering edge cases
  (empty/negative inputs), a stateful class, and a multi-function ask — not memorized
  toy classics.
- **Roadmap doc** — `docs/superpowers/plans/2026-07-04-discriminative-scoring-v2-plan.md`
  sequences the full v2 initiative (this scorer, the full spec, raw-vs-scaffolded,
  pipeline economics, ToC-aware scheduling).
- 12 new tests in `tests/test_scoring_execute.py` plus dispatch coverage in
  `tests/test_scoring_dispatch.py`. Test suite: 130 → 144.

## v0.6.0 — 2026-06-21

### Post-v0.5.0 additions — session 3

### `gauntlet add-case` CLI helper
- **`gauntlet add-case <capability>`** — interactive command to add a new test case to an
  existing battery. Prompts for case ID (validates uniqueness), scoring method
  (`exact`, `regex`, `json-schema`, `conventional-commit`, `compilable-code`, `judge`),
  scorer-specific params (`expect`, `pattern`, `rubric`, `schema_file`), and prompt text
  (or `--from-file` to read from an existing file). Writes the prompt to
  `cases/<capability>/<id>.txt` and appends the case block to the battery YAML while
  preserving all existing formatting.
- 10 new tests covering every scoring method, duplicate-ID retry loop, `--from-file` flag,
  empty `cases: []` battery handling, and post-write round-trip loading.
- Test suite: 117 → 127 tests.

---

### Post-v0.5.0 additions — session 2

### TTFT streaming
- **SSE streaming** — `OpenAIClient.chat()` switched from a blocking POST to an SSE
  stream (`stream=True` + `stream_options.include_usage=True`). Time-to-first-token
  is now recorded when the first content chunk arrives; text is assembled from deltas;
  token counts come from the final `usage` chunk. `ttft_p50_s` is now populated on
  every run instead of always being `null`.
- **Shared test helper** — `tests/helpers.py` provides an `sse()` builder for
  MockTransport handlers; all chat-completion mock handlers updated to SSE format.

### Battery matrix expansion
- **`code-debug` battery (4 cases):** deterministic bug-fix verification — missing
  `return` statement, wrong arithmetic operator, off-by-one index error, inverted
  conditional. First three scored with `regex` to verify the specific fix; fourth
  with `compilable-code`.
- **`reasoning` battery (4 cases):** exact numeric/word answers — arithmetic word
  problem, percentage discount, doubling number sequence, 3-person logic deduction.
- **`classify` battery (5 cases):** exact single-word label output — sentiment
  (positive/negative), topic (technology), urgency triage (high), intent routing
  (billing). All scored with `exact`.
- Battery count: 4 → 7. Test suite stays at 117 (new batteries covered by
  `test_seeded_batteries_load_clean` and `test_seeded_case_prompt_files_exist`).

---

## Post-v0.5.0 additions — 2026-06-21

### Thinking-model correctness
- **Think-tag stripping** — `runner.py` strips `<think>…</think>` blocks (compiled
  regex, case-insensitive, dotall) from model output before ALL scoring paths.
  Thinking models (qwen3, openthinker) were producing compilation failures,
  commit-format mismatches, and JSON parse errors because chain-of-thought was
  included in the scored text. Same stripping applied to judge outputs before JSON
  verdict parse (the judge path was caught and fixed first in an earlier commit).

### Parallel orchestration
- **`gauntlet orchestrate`** — new command that runs the battery matrix across
  multiple targets in parallel using `concurrent.futures.ThreadPoolExecutor`. Each
  target runs in its own thread; a compact summary table is printed on completion
  alongside the per-target scorecard paths.

### Judge pool quality
- **`judge: false` flag** — `ModelProfile` now accepts `judge: false` to exclude a
  model from the judge pool. Models with known verdict-format problems can be
  blacklisted without removing them from the test roster. `tavernari/git-commit-message`
  is the first model so marked.

### Token metrics and cost-savings reporting
- **`pricing.py`** — frontier pricing table (Anthropic: Fable 5, Opus 4.8, Sonnet 4.6,
  Haiku 4.5; OpenAI: gpt-5.5, gpt-5.4, gpt-5.4-mini, gpt-5.4-nano, gpt-5.3-codex).
  `savings_summary()` computes what the same token budget would have cost at each
  frontier tier and renders a Markdown cost-savings section appended to every scorecard
  report. Default comparison baselines: Claude Sonnet 4.6 + Claude Haiku 4.5.
- **Token accumulation** — `run_cell()` accumulates `prompt_tokens` and
  `completion_tokens` separately from the API `usage` field. `Cell` carries both plus
  `ttft_p50_s` (median time-to-first-token, wired through but populated only when
  streaming). `tokens_per_s` corrected to use completion tokens only (previously
  used total tokens, overstating generation throughput).

### Battery expansion
- 19 new test cases across all four starter batteries:
  - `commit-msg`: feat with class body, error-handling refactor, breaking API change, large-scale architectural refactor
  - `code-gen`: binary search, LRU cache, palindrome check, CSV parsing
  - `extract-json`: contact card, event announcement, product list (with JSON schema)
  - `summarize-short`: technical article, long-form article, meeting notes with action items
- Test suite: 106 → 115 tests.

---

## v0.5.0 — 2026-06-14 (first public release)

First public release of Gauntlet. Delivers the complete pipeline (design phases
0–10): typed contracts + config, the single-HTTP-boundary `OpenAIClient`, metadata
enrichment, deterministic + judge scoring, the privacy-aware scorecard, the pure
sequencer, the resumable runner, the three special evaluations (`depth`, `embed`,
`baseline`), and a seeded starter set of batteries. 106 tests; MIT licensed.

Pre-release housekeeping for going public: decoupled from any external knowledge
base, scrubbed a committed Tailscale IP from history, and genericized example
hostnames to `box-a` / `box-b`.

---

The full-spec build shipped as four sequential plans (design phases 0–10). Each
plan was a feature branch → PR → merge to `master`, executed inline with TDD. This
file preserves the per-plan delivery narrative (the PRs themselves were process
artifacts and are not retained).

## Plan 1 — Foundation (phases 0–2)
- **Scaffold** — Python package, Typer CLI (`gauntlet version` / `targets`), pytest with an opt-in `live` marker (deselected by default).
- **Privacy** — `.gitignore` hardened; the scorecard contract has **no `base_url`/IP field** by construction; box identity split into a private hostname vs a public hardware label.
- **Contracts & config** — `errors.py` (typed taxonomy), `config.py` (`Target`/`Box`/`ModelProfile`, `keep_list` glob, out-of-tree config resolution + safe loader), `battery.py` (`Battery`/`Case`, malformed files skipped + reported), `models.py` (scorecard contracts).
- **Client + enrichment** — `OpenAIClient` (sole HTTP boundary; chat + embeddings; typed errors); LM Studio (`/api/v1/models`) + Ollama (`/api/tags`) metadata adapters built against real captured payloads.
- **`gauntlet targets`** — lists each target's models with hardware label, size, quant (metadata only, no model loads).
- 24 tests.

## Plan 2 — Scoring & Scorecard (phases 3–4)
- **Deterministic scorers** (`gauntlet/scoring/`) — exact, regex, json-schema, conventional-commit, compilable-code; pure functions over output strings, fence/prose tolerant.
- **`score_case` dispatch** — wires a `Case` to the right scorer; returns a `NEEDS_JUDGE` sentinel for judge cases.
- **Judge path** (`scoring/judge.py`) — strict-JSON verdict parsing, **same-family guard** (a judge never grades its own family), **unscored-on-garbage** (never silently 0).
- **Scorecard** (`gauntlet/scorecard.py`) — `aggregate_cell` (quality excludes unscored, pass_rate over all cases), JSON emit with `--share` dropping the hostname, a Markdown report, and a pre-write **IP/URL leak guard**.
- **`gauntlet report`** — renders Markdown from a scorecard JSON; UTF-8 console so the unscored em-dash doesn't garble on Windows.
- 60 tests.

## Plan 3 — Runner (phases 5–7)
- **`sequencer.py` (pure)** — `build_cells` (work matrix: profile × applicable batteries, `context_floor` filter, `keep_list` exclusion), `estimate_footprint_gb` (weights + coarse KV; `None` when size unknown), `plan_run` (load-profile-outer groups — busy boxes defer, broad models exclusive, tight models co-reside up to the box VRAM budget, unknown footprint → exclusive).
- **`runner.py`** — append-only `cells.jsonl` checkpoint + `meta.json`; `run_cell` (deterministic + judge scoring, latency p50 / tokens-per-sec, errored cases recorded as unscored failures); `execute_plan` (per-target clients, `--resume` skip); `assemble_scorecard`.
- **`gauntlet run`** — `--config/--batteries/--prompts/--out/--model/--resume/--run-id/--share`. The run never aborts: unreachable/load-fail → errored cell, busy → deferred, ineligible judge → unscored.
- First plan that does real inference — gated behind injected clients + the `-m live` marker; the live suite never targets a gaming box.
- 83 tests.

## Plan 4 — Advanced (phases 8–10)
- **Context-depth** (`gauntlet/batteries/context_depth.py`) — needle-at-depth retrieval; pure core (`build_haystack`, `score_retrieval`, `effective_context`) + `run_context_depth`. `gauntlet depth` fills `context_depth[]`.
- **Embeddings** (`gauntlet/batteries/embed.py`) — retrieval recall@k; pure core (`cosine`, `rank_indices`, `recall_at_k`) + `run_embed_cell`. `gauntlet embed` emits an `embed` cell.
- **Frontier baseline** (`gauntlet/baseline.py`) — pure `compute_gaps` (local champion vs frontier, skips unscored); `gauntlet baseline` is **env-key gated** (`GAUNTLET_FRONTIER_API_KEY`) — never runs by default.
- **Scorecard merge** — `merge_into_scorecard` enriches a prior run's scorecard through the same leak guard / `--share`.
- **Seeded content** — `batteries/{commit-msg,extract-json,code-gen,summarize-short}.yaml` + `cases/**` + `cases/embed/corpus.yaml` — a starter set covering every deterministic scorer plus a judge case.
- **Docs** — README command reference, `batteries/README.md` authoring guide.
- 106 tests.

## Post-build housekeeping
- Decoupled the repo from any external knowledge base; `CLAUDE.md` is now a
  self-contained standalone-app guide. See `docs/decisions.md`.
- Privacy remediation: scrubbed a real Tailscale IP that had been committed,
  rewrote history to purge it, and recreated the remote from clean history. See
  `docs/decisions.md` (D-2026-06-13c).
