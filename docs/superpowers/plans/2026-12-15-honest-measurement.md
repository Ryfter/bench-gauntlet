# Honest measurement (step 1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A score always shows how many answers it rests on, every finished answer is on disk the moment it finishes, a run that stops resumes at the next case, and cut-off replies get one longer second try.

**Architecture:** `run_cell` hands each finished case to a sink as a `CaseRecord` (result plus reply text, token counts and timing). The sink appends one JSON line to `cases.jsonl` in the private run folder. On resume, finished cases are read back from that file and skipped, and the cell is rebuilt from stored plus new results. Reports and the end-of-run summary print `quality (n of m scored)` and warn below 80%.

**Tech Stack:** Python 3.12+, Pydantic, Typer, pytest. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-14-measure-and-optimize-design.md`, section "Step 1: honest measurement" (approved 2026-12-15).

## Global Constraints

- Reply text lives only in the private run folder (`cases.jsonl` under `runner.private_run_root()`). It must never appear in `scorecards/`, `--share` output, `scorecard.json`, the Markdown or HTML reports, or any `Cell` field.
- No hostnames, addresses or logins in tracked files or exported files. Test fixtures use TEST-NET (`203.0.113.0/24`) and placeholders such as `<box-b-host>`.
- All HTTP stays in `llm_bench_local/client.py`. Tests fake the client.
- A case that could not be scored stays `score=None`, never 0.0 (scoring-honesty invariant).
- Coverage warning bar: **80%** (`COVERAGE_WARN = 0.8`).
- Cut-off retry: once, with `battery.max_tokens * 2`; then leave unscored and count it.
- Windows and Linux CI must pass. Open files with `encoding="utf-8"`.
- Do not run any benchmark or send any model request. Tests only. Test command: `PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -q -p no:cacheprovider --basetemp=<fresh dir>`; also `ruff check llm_bench_local tests` and `mypy llm_bench_local tests`.
- Out of scope here (the handoff lists them): judge after answering, `--deadline`, `release` after a killed run.

## Review Focus

- Replies never leak into any exported file (`scorecard.json`, `--share`, Markdown, HTML).
- A run killed mid-cell keeps every finished case, and the last line of `cases.jsonl` may be torn: the reader skips it.
- Resume re-runs a case that failed to reach the model (transport or load error) but never re-runs a finished one, and never counts a case twice.
- A resumed cell's quality, pass rate and coverage equal what an uninterrupted run would have given.
- A reply that is cut off but already correct is not retried; a reply that fails for a reason other than the cut is not retried.

---

### Task 1: Append-only JSON lines

**Files:**
- Modify: `llm_bench_local/persist.py`
- Test: `tests/test_persist_append.py` (new)

**Interfaces:**
- Produces: `append_jsonl(path: str | Path, row: dict[str, Any]) -> None` — creates parent folders, appends `json.dumps(row, ensure_ascii=False) + "\n"` in one write, flushes and `os.fsync`s. If the file's last byte is not `\n` (a torn tail from a killed run), writes a `\n` first so the new row starts on its own line.
- Produces: `latest_by_key(rows: Iterable[dict[str, Any]], key_fn: Callable[[dict[str, Any]], Any]) -> list[dict[str, Any]]` — one row per key, the last one wins, order of first appearance.
- Consumes: existing `read_jsonl_objects` (skips blank and torn lines).

- [ ] **Step 1: Write the failing tests.** `test_append_adds_one_line_per_row`; `test_append_creates_the_folder`; `test_append_after_a_torn_tail_starts_a_new_line` (write `'{"a": 1}\n{"b"'` by hand, append `{"c": 3}`, `read_jsonl_objects` returns the first and last objects); `test_unicode_survives` (reply with `½` and `°F`); `test_latest_by_key_last_one_wins_in_first_seen_order`.
- [ ] **Step 2:** Run `tests/test_persist_append.py`. Expected: `ImportError: cannot import name 'append_jsonl'`.
- [ ] **Step 3:** Implement both functions.
- [ ] **Step 4:** Run it again. Expected: pass.
- [ ] **Step 5: Commit.**
```bash
git add llm_bench_local/persist.py tests/test_persist_append.py
git commit -m "feat: append-only JSON lines with last-one-wins reading"
```

---

### Task 2: Save each case as it finishes; resume per case

**Files:**
- Modify: `llm_bench_local/models.py` (add `CaseRecord`)
- Modify: `llm_bench_local/runner.py` (`run_cell` at ~line 296, `append_case_rows` at ~244, the `execute_plan` call at ~671)
- Modify: `scripts/analyze_fleet.py` (load `cases.jsonl` through `latest_by_key`, key = model, target, context, capability, case_id; around line 767)
- Test: `tests/test_case_records.py` (new); update `tests/test_runner_cell.py` and `tests/test_runner_execute.py` where they use the old `case_sink(results)` signature

**Interfaces:**
- Produces in `models.py`:
```python
class CaseRecord(BaseModel):
    result: CaseResult
    reply: str = ""                 # what the model said (think-tags kept)
    truncated: bool = False
    retried: bool = False           # Task 3 sets this
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    latency_s: float | None = None
    ttft_s: float | None = None
    finished: bool = True           # False: never reached the model; resume runs it again
```
- Produces in `runner.py`:
  - `run_cell(..., case_sink: Callable[[CaseRecord], None] | None = None, resumed: dict[str, CaseRecord] | None = None, ...)` — after each case calls `case_sink(record)`; a case whose id is in `resumed` is not sent to the model and not sunk again, but its result, tokens and latency count in the cell exactly as if it had just run. `on_case` still ticks for every case.
  - `append_case_record(paths: RunPaths, *, model: str, target: str | None, context: int, capability: str, record: CaseRecord) -> None` — one `persist.append_jsonl` row with the existing flat fields (`model, target, context, capability, case_id, tier, dimension, arm, score, passed, failure_mode`, plus `pair` when set) and new flat fields: `method, detail, integrity_violations, constraint_violations, reply, truncated, retried, prompt_tokens, completion_tokens, latency_s, ttft_s, finished`.
  - `read_case_records(paths: RunPaths, *, model: str, target: str | None, context: int, capability: str) -> dict[str, CaseRecord]` — rows for that profile and capability, last-wins per `case_id`, only rows with `finished` true (rows without the field are ignored: they come from older runs and have no reply or timing).
- Removes: `append_case_rows`. Update every caller and test.

- [ ] **Step 1: Write the failing tests in `tests/test_case_records.py`.** Mirror the fake client and battery builder in `tests/test_runner_cell.py`. Tests:
  - `test_every_case_is_sunk_as_it_finishes`: a 3-case battery; the sink sees records in order, the first before the client is asked for the second (record the call order in one list).
  - `test_record_carries_the_reply_and_timing`: reply text, tokens and `latency_s` equal the fake client's.
  - `test_killed_run_keeps_finished_cases`: client raises `KeyboardInterrupt` on the 3rd case; the sink was called twice and two lines are on disk in `cases.jsonl` with their replies.
  - `test_resume_skips_finished_cases_and_matches_an_uninterrupted_run`: run 5 cases with the 4th and 5th interrupted; resume with `read_case_records`; the client is asked for exactly 2 prompts; the resulting `Cell` has the same `quality`, `pass_rate`, `scored_coverage`, `cases` as an uninterrupted run.
  - `test_a_transport_error_case_is_run_again_on_resume`: first run has case 2 raise `errors.LLMBenchError`; its row has `finished` false; resume asks the client for case 2 only.
  - `test_rows_from_older_runs_without_finished_are_ignored`: hand-write a row lacking `finished`; `read_case_records` returns `{}`.
  - `test_a_torn_last_line_is_skipped`.
  - `test_a_resumed_case_that_is_no_longer_in_the_battery_is_ignored`.
  - `test_execute_plan_resumes_a_half_finished_cell`: use the harness in `tests/test_runner_execute.py`; write two finished case rows for a cell with no `cells.jsonl` row; `execute_plan(..., resume=True)` asks the fake client for the rest only.
  - `test_replies_stay_out_of_every_exported_file`: run a cell with reply text `SECRET-REPLY-TEXT`, assemble and write the scorecard (JSON, Markdown, HTML, and the `--share` form, as `tests/test_scorecard_json.py` and `tests/test_report_html.py` do); no output contains the text; `cases.jsonl` does.
- [ ] **Step 2: Run them.** Expected: failures from the missing `CaseRecord` / new signatures.
- [ ] **Step 3: Implement.** `run_cell` builds a `CaseRecord` for every branch (reply received, integrity error, transport error with `finished=False`, no eligible judge, judge failure). Keep the think-tag stripping for scoring; store the raw reply text.
- [ ] **Step 4: Wire `execute_plan`.** Replace the `case_sink` lambda with one that calls `append_case_record`; before `run_cell`, build `resumed` with `read_case_records` when `resume` is true (empty dict otherwise).
- [ ] **Step 5: Update `scripts/analyze_fleet.py`** to dedupe `cases.jsonl` rows with `persist.latest_by_key`. Add a test in the existing analyze-fleet test file (find it with `grep -ln analyze_fleet tests/*.py`) that duplicate rows count once.
- [ ] **Step 6:** Run the new tests, then the whole suite, ruff and mypy. Expected: all pass.
- [ ] **Step 7: Commit.**
```bash
git add llm_bench_local/models.py llm_bench_local/runner.py scripts/analyze_fleet.py tests/test_case_records.py tests/test_runner_cell.py tests/test_runner_execute.py
git commit -m "feat: save every case as it finishes and resume per case"
```
(Add any other test file you had to update to the `git add` line; stage by name.)

---

### Task 3: Retry a cut-off reply once with twice the budget

**Files:**
- Modify: `llm_bench_local/runner.py` (`run_cell`)
- Test: `tests/test_truncation_retry.py` (new); `tests/test_truncation_attribution.py` stays as is

**Interfaces:**
- Consumes: `attribute_truncation(result, truncated=...)`, `CaseRecord.retried`, `battery.max_tokens`.
- Produces: in `run_cell`, after scoring a non-judge case from a reply with `reply.truncated` true, if `attribute_truncation(result, truncated=True)` would change the result (that is, the failure is one the cut explains), call `client.chat(model=model, prompt=prompt, max_tokens=battery.max_tokens * 2)` once, score that reply, apply `attribute_truncation` with the second reply's `truncated`, and use it. The record has `retried=True`, the second reply's text, tokens and timing. Latencies and token totals in the cell include both calls.

- [ ] **Step 1: Write the failing tests** with a fake client that records `max_tokens` per call and returns scripted `ChatResult`s (`finish_reason="length"` for cut-off):
  - `test_cut_off_failure_is_retried_with_double_budget`: calls are `[N, 2N]`.
  - `test_retry_that_finishes_is_scored_normally`: second reply passes; result passed, `retried` true.
  - `test_retry_that_is_cut_off_again_stays_unscored_and_counted`: exactly two calls; `failure_mode == "truncated"`, `score is None`, cell `scored_coverage` below 1.
  - `test_a_cut_off_reply_that_already_passes_is_not_retried`: one call.
  - `test_a_failure_the_cut_does_not_explain_is_not_retried`: use a `code-exec`-style `wrong_answer` result (as `tests/test_truncation_attribution.py` does): one call.
  - `test_retry_is_recorded_in_the_case_row`: row has `retried` true and the second reply text.
- [ ] **Step 2:** Run. Expected: failures (one call only).
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the new tests, then the whole suite, ruff, mypy.
- [ ] **Step 5: Commit.**
```bash
git add llm_bench_local/runner.py tests/test_truncation_retry.py
git commit -m "feat: retry a cut-off reply once with twice the budget"
```

---

### Task 4: Coverage beside quality

**Files:**
- Modify: `llm_bench_local/scorecard.py` (table at ~lines 448-456 and 491-501; add helpers)
- Modify: `llm_bench_local/report_html.py` (~lines 31, 110, 128, 139; the table header at ~226)
- Modify: `llm_bench_local/cli.py` (`run`, after the cells are produced)
- Test: `tests/test_coverage_display.py` (new); extend `tests/test_scorecard_markdown.py` / `tests/test_report_html.py` only if an existing assertion breaks

**Interfaces:**
- Produces in `scorecard.py`:
  - `COVERAGE_WARN = 0.8`
  - `scored_count(cell: Cell) -> int | None` — `round(cell.scored_coverage * cell.cases)`, or `None` when coverage is unknown.
  - `quality_with_coverage(cell: Cell) -> str` — `"0.81 (24 of 70 scored)"`; `"—"`-style missing quality as `_fmt` does, still followed by the count; appends ` ⚠` when coverage is below `COVERAGE_WARN`; plain `_fmt(quality)` when coverage is unknown.
  - `low_coverage_cells(cells: list[Cell]) -> list[Cell]` — cells with known coverage below `COVERAGE_WARN`.
- Consumes: `Cell.scored_coverage`, `Cell.cases` (already saved; shown nowhere today).

- [ ] **Step 1: Write the failing tests.** Build `Cell`s with `aggregate_cell` from `CaseResult` lists (24 scored of 70 → `"0.81 (24 of 70 scored)"` needs quality 0.81: choose scores that average to it, or assert only the parenthetical). Tests:
  - `test_scored_count_matches_the_results`.
  - `test_quality_with_coverage_shows_the_counts`.
  - `test_low_coverage_is_marked` and `test_full_coverage_is_not_marked` (exactly 0.8 is not low).
  - `test_unknown_coverage_falls_back_to_plain_quality`.
  - `test_markdown_report_shows_coverage` (render with `render_markdown` on a scorecard with one low-coverage cell; the output contains `of 70 scored` and `⚠`).
  - `test_html_report_shows_coverage`.
  - `test_low_coverage_cells_lists_only_the_low_ones`.
  - `test_run_prints_a_coverage_warning` (use the CLI test pattern in `tests/test_cli_run.py` with a faked `execute_plan` returning a low-coverage cell; output names the model and capability and says how many were scored).
- [ ] **Step 2:** Run. Expected: `ImportError` / missing text.
- [ ] **Step 3:** Implement; use `quality_with_coverage` wherever a `Cell`'s quality is printed in the two reports (not in the champion or theme rollups, which are case-weighted means over many cells and have no single count; leave those as they are). In `cli.run`, after the run, echo one line per low cell: `warning: <model> <capability>: only <n> of <m> cases scored (<pct>%); read its quality with care.`
- [ ] **Step 4:** Run the new tests, then the whole suite, ruff, mypy.
- [ ] **Step 5: Commit.**
```bash
git add llm_bench_local/scorecard.py llm_bench_local/report_html.py llm_bench_local/cli.py tests/test_coverage_display.py
git commit -m "feat: show how many cases a score rests on"
```
(Stage any existing test file you had to update, by name.)

---

### Task 5: Docs

**Files:**
- Modify: `CHANGELOG.md` (under `## Unreleased`), `batteries/README.md` and `README.md` only where they describe `cases.jsonl`, resume or the quality column.

- [ ] **Step 1:** `grep -n "cases.jsonl\|--resume\|scored_coverage" README.md AGENTS.md batteries/README.md docs/*.md` (skip dated specs, plans, decisions) and update live descriptions: cases are saved as they finish; resume continues at the next case; `cases.jsonl` now holds replies and stays private.
- [ ] **Step 2:** Add to `CHANGELOG.md`: Added — per-case saving and resume, cut-off retry, coverage beside quality with an 80% warning; note that replies are in the private run folder only.
- [ ] **Step 3:** Run the whole suite, including `tests/test_tracked_privacy.py`, ruff and mypy.
- [ ] **Step 4: Commit.**
```bash
git add CHANGELOG.md README.md batteries/README.md
git commit -m "docs: per-case saving, retry and coverage"
```
