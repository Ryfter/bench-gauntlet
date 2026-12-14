# llm-bench-local — agent guide (read first)

Claude Code, Codex, Gemini/agy and other agents read this file natively. It is the single agent guide for this repo; there is no `CLAUDE.md` (a `CLAUDE.md` would stop Claude Code from reading this file).

llm-bench-local is a **standalone** application: it autonomously benchmarks local LLMs
across many capabilities and emits a scorecard rating *which model is best at which
job, at what resource cost*. Its scorecard is the contract a task router reads to
pick local LLMs as tools (`docs/scorecard-consumption.md`), but llm-bench-local has **no
build/runtime dependency on any other repo**, and we keep it that way. It was
first built to feed Baton, which is now archived; mentions of Baton in dated specs,
plans, reviews and decision records are history.

All design, decisions, and lessons live **in this repo**. Do not reference or write
to any external knowledge base.

## Where things live
- **Purpose / "why":** `docs/2026-06-11-gauntlet-design.md` (purpose, non-goals, the 8 decisions).
- **Build design / "how":** `docs/2026-06-12-gauntlet-build-design.md`.
- **Implementation plans:** `docs/superpowers/plans/`.
- **Battery authoring:** `batteries/README.md`.
- **New architecture/coding decisions:** add a dated note under `docs/` (keep the
  rationale with the code it governs; don't send it to an external KB).

## Invariants — do not break
- **Privacy (hard rule):** personal network info (Tailscale IPs, hostnames, logins,
  endpoints) must be *physically incapable* of entering the public tree — not merely
  gitignored. The scorecard schema has no base_url/IP field; box identity is dual
  (private hostname vs public hardware label); `targets.yaml` and `scorecards/` are
  gitignored; `--share` drops hostnames; a pre-write leak guard rejects IP/URL in
  emitted scorecards. Never commit a real IP/host — use placeholders
  (`<box-b-host>`) in docs and TEST-NET (`203.0.113.0/24`) in test fixtures.
- **HTTP boundary:** `llm_bench_local/client.py` (`OpenAIClient`) is the ONLY component that
  performs HTTP. Everything else stays pure-logic-testable.
- **Resource safety:** real inference targets a headless box. Never run inference
  against a box being gamed on — mark it `busy: true` to defer its cells. The
  frontier baseline never runs without `LLM_BENCH_LOCAL_FRONTIER_API_KEY`.
- **Scoring honesty:** deterministic scorers preferred; an LLM judge never grades its
  own model family; an unjudgeable case is `unscored`, never silently 0.

## Tests
Pure-logic TDD is the default suite (`.venv/Scripts/python -m pytest`, no network).
Live integration is opt-in (`pytest -m live`) and is metadata-only or
headless-box-only — the live suite never targets a gaming box.
CI also runs `ruff check llm_bench_local tests` and `mypy llm_bench_local tests` (both in the
`[dev]` extra); run them before opening a PR.

## Branch state and code-gen scoring (2026-12-12)

`master` holds all reviewed and remediated work; **branch new work off `master`**
and merge it back by PR, so branches do not stack up unmerged again.

Item #1 of
**[the discriminative scoring v2 roadmap](docs/superpowers/plans/2026-07-04-discriminative-scoring-v2-plan.md)**
is in. Analyse a finished fleet run with `scripts/analyze_fleet.py <run_dir>`.

- `code-exec` scoring — candidate code runs in a subprocess sandbox against hidden
  asserts; score is the **fraction passed**, not whether it parses. Replaces
  `compilable-code`, which scored ~1.0 for every model and measured nothing.
- **Run sizes** `--suite quick|medium|full` (27 / 103 / 289 cases; `llm_bench_local/suites.py`).
  When you add a battery, give it a cap there.
- **code-gen: 108 cases across 12 dimensions** with a T1–T4 difficulty ladder. The fleet is
  1B–30B local models, so all-1.0 and all-0.0 are equally non-discriminative;
  the ladder exists to spread scores. See **[batteries/README.md](batteries/README.md)**.
- Structured `failure_mode` + per-tier scorecard profile, so a scorecard says *why*
  a model missed — the capability-gap vs working-memory distinction a router needs.
- A benchmark-integrity layer:
  **[threat model](docs/2026-07-25-benchmark-integrity-threat-model.md)**. It blocks
  casual cheating and is **explicitly not a security boundary** — in-process grading
  is structurally reachable. Do not describe it as more than it is.

Two rules that are easy to violate by accident:

1. **Every case must prove itself.** A case only enters the battery if its reference
   solution scores exactly 1.0 and a deliberately-wrong solution scores below it,
   enforced by `tests/test_case_validation.py`. Never hand-add a case to
   `batteries/code-gen.yaml` — the YAML is generated from
   `cases/code-gen/registry.json`. Use
   **[scripts/battery-authoring/](scripts/battery-authoring/README.md)**.
2. **Test on Windows, not just Linux.** Kevin runs llm-bench-local on Windows. An earlier
   cloud-authored change shipped POSIX-only process teardown (`os.killpg`/`SIGKILL`)
   that broke every sandbox timeout on his box while passing CI on Linux.
3. **A scorer bug looks exactly like a model failure.** `_strip_fences` only
   unwrapped replies that *started* with a fence, so every "Here's the solution:"
   preamble went to `ast.parse` and came back `syntax_error` — 62 of 108 cases on
   llama-3.2-1b, quality 0.139 instead of 0.338. Nothing about the output said
   "harness bug"; it read as a weak model. Before believing a surprising number,
   check the extraction path. `code-exec` now uses `extract_code`; the other
   batteries deliberately still don't, because their prompts say "Output ONLY …"
   and prose there is a real instruction-following failure worth measuring.

Items #2–5 (v2 spec, raw-vs-scaffolded, pipeline economics, ToC scheduler) need
local inference and/or design sign-off — not autonomously actionable.
