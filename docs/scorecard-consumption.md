# Scorecard consumption

How a task router or orchestrator seating local models should read llm-bench-local
outputs without re-implementing join logic or leaking private topology.

## Where data lives

- **Run directory:** `scorecards/<run-id>/` — append-only, gitignored, box-private.
- **Required:** `cells.jsonl` (one aggregated row per model × capability × context).
- **Optional:** `cases.jsonl` (per-case rows; needed for dimension/tier/failure-mode joins).
  Each row is written as the case finishes and may appear more than once (an errored case that was run again): the last row for a case wins. Rows also hold the model's reply text, so this file is private to the run folder and is never part of an export.
- **Coverage:** every cell carries `scored_coverage` (scored cases / cases) and `cases`; read `quality` together with them. Below 0.8 the number rests on too few answers.
- **Metadata:** `meta.json` holds `id`, `date`, `gauntlet_version` only.
- **Canonical JSON:** legacy `scorecards/<run-id>.json` may exist; prefer the directory layout for resume and analysis tools.

## Cell schema (what a router acts on)

Each `cells.jsonl` row:

| Field | Use |
|---|---|
| `model` | Model ID at the endpoint |
| `box` | **Hardware label** only (e.g. `RTX 5090 desktop`) — safe to share |
| `target` | Private hostname/id — **strip before external prompts** |
| `context` | Load profile context depth |
| `capability` | Job type (commit-msg, code-gen, …) |
| `quality` | Mean score; **null = unscored, never treat as 0** |
| `pass_rate` | Fraction of cases passing threshold |
| `tokens_per_s`, `latency_p50_s`, `ttft_p50_s` | Cost / speed bars |
| `quality_by_dimension` | Per-dimension means (code-gen axes) |
| `quality_by_tier` | T1–T4 ladder (capability shape) |
| `failure_modes` | Aggregated counts — scaffolding vs capability-gap signal |
| `integrity` | Non-null → cell unreliable; exclude from routing |

There is **no** `base_url` or IP field by design.

## Choosing a run

1. Prefer the **newest finished** directory with `cells.jsonl` and no in-flight errors.
2. Richer runs have more cells (models × capabilities) and optional `cases.jsonl`.
3. Use `scripts/analyze_fleet.py <run-dir>` for a routing Markdown report (null-safe).

## Seating rules for local models

- Match **capability** first, then filter by `box` hardware label for the seat (5090 vs 2070).
- Apply quality floor + `tokens_per_s` floor; prefer models with graceful tier profiles over erratic cliffs.
- For code-gen, read `failure_modes`: `wrong_answer`-dominant → scaffold candidate; `no_code_emitted` / `syntax_error` → do not scaffold.
- Never paste `target` hostnames into cloud prompts; use `box` + `model` + metrics only.
- **5090 constraint:** only one inference stack unbusy at a time (`box-b-lms` XOR `box-b-oll`).

## Share / export

- `llm-bench-local report <scorecard.json> --share` drops hostnames.
- Pre-write leak guard rejects IPs/URLs in emitted output.
- Commit **engine + docs** only; never commit `scorecards/` or `targets.yaml`.

## Related

- `README.md` — scorecard contract and privacy boundary
- `llm-bench-local report <scorecard.json> --html` — offline report with per-capability winners
