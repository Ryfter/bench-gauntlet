# Run markers and LM Link control Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `llm-bench-local status` sees every run on the machine, and `llm-bench-local link on|off|status` turns LM Link on and off without a hand-typed `lms` command.

**Architecture:** Each run writes its own marker file in a fixed per-user folder (inside the private run root) instead of one shared file at a path relative to the working folder. `status`, `release` and the overlay lamp read all markers. LM Link control is a thin wrapper over `lms link enable|disable`, kept behind one seam in `vram.py` so tests never run `lms`.

**Tech Stack:** Python 3.12+, Typer, Pydantic, pytest. No new dependencies.

**Spec:** `docs/superpowers/specs/2026-12-14-measure-and-optimize-design.md` (the owner approved these two extras on 2026-12-15 beside steps 1 and 2; they are small enough to carry no design of their own). Root cause of the marker bug: `DEFAULT_STATUS_PATH = Path("scorecards") / ".running.json"` is relative to the working folder and is one file. A run started from another folder is invisible to `status`, and two runs in one folder share the file, so whichever ends first deletes it and `status` says idle while the other still runs.

## Global Constraints

- No hostnames, addresses or logins in tracked files or in any file the tool writes. LM Link device names may be printed to the terminal only, never saved.
- All HTTP stays in `llm_bench_local/client.py`. This plan adds none.
- Never use `os.kill(pid, 0)` to probe liveness (it kills the process on Windows). Use `RunStatus.is_alive`.
- Non-live tests must not run `lms`: `tests/conftest.py` blocks it. Fake the seam `vram._lms`.
- Windows and Linux CI must pass. Marker file names must be valid on both.
- Run tests with `PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -q -p no:cacheprovider --basetemp=<fresh dir>`; also `ruff check llm_bench_local tests` and `mypy llm_bench_local tests`.
- Do not run any benchmark or send any model request. Tests only.

## Review Focus

- A killed run's stale marker next to a live run's marker: `status` shows both, and `release` clears only the dead one.
- The marker folder does not exist yet: `status` says idle, nothing crashes.
- A `--run-id` containing path separators or `..` cannot write outside the marker folder.
- `link off` while a run is alive is refused unless `--force`; `link on` is never refused.
- `lms` not installed: `link` says so and exits 1, no traceback.

---

### Task 1: One marker per run

**Files:**
- Modify: `llm_bench_local/runstatus.py` (remove `DEFAULT_STATUS_PATH`; add the functions below)
- Modify: `llm_bench_local/cli.py` (`status`, `release`, `run`; around lines 100-130, 225-260, 306 and 374)
- Modify: `llm_bench_local/overlay.py` (line 26 import; `run_overlay` at line 172 and its use of `read_status` at line 254)
- Modify: `tests/test_runstatus.py` only if an import breaks
- Test: `tests/test_run_markers.py` (new)

**Interfaces:**
- Produces, in `llm_bench_local/runstatus.py`:
  - `marker_dir() -> Path` — `runner.private_run_root() / ".running"`. Import `private_run_root` inside the function (runner imports runstatus).
  - `marker_path(run_id: str) -> Path` — `marker_dir() / f"{safe}.json"` where `safe` is `run_id` with every character outside `A-Z a-z 0-9 . _ -` replaced by `_`, and a leading `.` replaced too.
  - `list_statuses(directory: Path | None = None) -> list[RunStatus]` — every readable `*.json` in the folder (default `marker_dir()`), newest `updated_at` first; a missing folder or unreadable file is skipped, never an error.
  - `current_status(directory: Path | None = None) -> RunStatus | None` — the newest status whose `is_alive` is true, else `None`.
- Unchanged: `write_status`, `read_status`, `clear_status`, `RunStatus`, and `execute_plan(status_path=...)`.
- Consumes: nothing from other tasks.

- [ ] **Step 1: Write the failing tests in `tests/test_run_markers.py`.** Use `RunStatus(run_id=..., pid=os.getpid(), started_at=now_iso())` for a live run and a pid that is not running (reuse how `tests/test_runstatus.py::test_a_dead_pid_reads_as_not_alive` picks one) for a dead run. Tests:
  - `test_each_run_has_its_own_marker`: write markers for run ids `a` and `b`, `clear_status(marker_path("a"))`; `list_statuses()` returns exactly run `b`.
  - `test_markers_do_not_depend_on_the_working_folder`: `monkeypatch.chdir` to two different folders; `marker_path("r")` is equal in both and its parent is `private_run_root() / ".running"`.
  - `test_a_run_id_cannot_escape_the_marker_folder`: `marker_path("../../x/y")` has `.parent == marker_dir()` and no `..` in its name.
  - `test_current_status_skips_dead_runs`: a dead marker newer than a live one still yields the live one; only dead markers yields `None`.
  - `test_missing_marker_folder_is_idle`: `list_statuses()` is `[]` and `current_status()` is `None` when the folder does not exist.
  - `test_corrupt_marker_files_are_skipped`: one garbage file beside a good one returns only the good one.
  - `test_status_command_shows_every_live_run` (Typer `CliRunner` on `llm_bench_local.cli.app`; monkeypatch `telemetry.gpu_load` and `telemetry.system_memory` to return `None`): two live markers `run-one`, `run-two`; output contains `RUNNING` and both ids.
  - `test_status_command_says_idle_with_no_markers`: output contains `idle`.
  - `test_status_command_reports_a_stale_marker_beside_a_live_one`: output contains the dead run's id with `stale` and the live one with `RUNNING`.
  - `test_release_clears_only_dead_runs`: a live marker and a dead marker with `vram_before=[]`; monkeypatch `vram.release_after_run` to return `[]`; after `release`, the live marker file still exists and the dead one is gone.

- [ ] **Step 2: Run them and watch them fail.**
  Run: `PATH=/usr/bin:/bin PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -m pytest -q -p no:cacheprovider --basetemp=$(mktemp -d)/t tests/test_run_markers.py`
  Expected: failures with `ImportError`/`cannot import name 'marker_path'` (the functions are missing), not errors in the test setup.

- [ ] **Step 3: Implement the four functions in `runstatus.py` and delete `DEFAULT_STATUS_PATH`.** Sort `list_statuses` by `updated_at` descending (ISO strings sort correctly); fall back to `started_at` when `updated_at` is empty.

- [ ] **Step 4: Rewire the callers.**
  - `cli.run`: pass `status_path=marker_path(paths.root.name)` to `execute_plan` (the `paths` object exists before that call).
  - `cli.status`: loop over `list_statuses()`. For each: alive prints the existing RUNNING block; dead prints the existing stale-marker block (include `stale` in the line). No statuses prints the existing idle line. Keep the GPU and RAM lines after the loop.
  - `cli.release`: optional argument `run_id: str | None = typer.Argument(None)`. With no argument, handle every dead status; with one, only that run. A live run is refused (message and `Exit(code=1)` as today). Keep the existing "never recorded what was already loaded" refusal, per run. Clear each handled marker with `clear_status(marker_path(st.run_id))`.
  - `overlay.run_overlay(status_dir: Path | None = None)` calls `current_status(status_dir)` where it called `read_status(status_path)`.

- [ ] **Step 5: Run the new tests, then the whole suite, ruff and mypy.**
  Expected: all pass; no reference to `DEFAULT_STATUS_PATH` remains (`grep -rn DEFAULT_STATUS_PATH llm_bench_local tests` prints nothing).

- [ ] **Step 6: Commit.**
```bash
git add llm_bench_local/runstatus.py llm_bench_local/cli.py llm_bench_local/overlay.py tests/test_run_markers.py tests/test_runstatus.py
git commit -m "fix: one run marker per run, in a fixed folder, so status sees every run"
```

---

### Task 2: `llm-bench-local link on|off|status`

**Files:**
- Modify: `llm_bench_local/vram.py` (add the seam and `set_link`; reuse `_TEXT`, `_TIMEOUT_S`, `lms_available`)
- Modify: `llm_bench_local/cli.py` (new `link` command)
- Modify: `llm_bench_local/runner.py:550-555` (refusal message)
- Test: `tests/test_link_control.py` (new); extend the message assertion in `tests/test_one_model_at_a_time.py::test_lm_studio_run_is_refused_while_machines_are_linked`

**Interfaces:**
- Consumes: `runstatus.current_status() -> RunStatus | None` (Task 1); `vram.linked_devices() -> list[str]` (exists).
- Produces in `vram.py`:
  - `_lms(args: list[str]) -> subprocess.CompletedProcess[str] | None` — runs `lms <args>` with `_TEXT` and `_TIMEOUT_S`; `None` when `lms` is missing or the call raises `OSError`/`SubprocessError`. This is the only place `set_link` touches the process layer.
  - `set_link(enabled: bool) -> tuple[bool, str]` — runs `lms link enable` or `lms link disable`; `(True, first non-empty output line or "ok")` on exit code 0, else `(False, reason)`; `(False, "lms was not found on this computer")` when `_lms` returns `None`.
- Produces in `cli.py`: command `link(action: str = typer.Argument("status"), force: bool = typer.Option(False, "--force"))`, actions `on`, `off`, `status`. Any other action: print the choices and `typer.Exit(code=2)`.

- [ ] **Step 1: Write the failing tests in `tests/test_link_control.py`.** Fake the seam with `monkeypatch.setattr(vram, "_lms", fake)` where `fake` records `args` and returns `subprocess.CompletedProcess(args, 0, stdout="done\n", stderr="")`. Tests:
  - `test_set_link_off_runs_disable_and_on_runs_enable`: recorded args are `["link", "disable"]` then `["link", "enable"]`.
  - `test_set_link_reports_a_failed_command`: return code 1 with stderr `boom` gives `(False, "boom")`.
  - `test_set_link_without_lms_says_so`: `_lms` returns `None` gives `(False, "lms was not found on this computer")`.
  - `test_link_off_command_turns_it_off_and_reports_who_is_still_connected`: monkeypatch `vram.linked_devices` to `[]`; output mentions that no machines are connected; exit 0.
  - `test_link_off_is_refused_while_a_run_is_alive`: live marker written with `write_status(marker_path("r"), ...)`; `_lms` records nothing; exit code 1; output contains `--force`.
  - `test_link_off_force_goes_ahead_during_a_run`: same marker, `--force`, `_lms` recorded `["link", "disable"]`.
  - `test_link_on_is_never_refused`: live marker present, action `on`, `_lms` recorded `["link", "enable"]`.
  - `test_link_status_lists_connected_machines`: `linked_devices` returns `["box-b"]`; output contains `box-b` and does not call `_lms`.
  - `test_unknown_link_action_exits_2`.
  - `test_link_output_is_not_written_anywhere`: after `link status` with `["box-b"]`, no file under `tmp_path` or the private run root contains `box-b`.

- [ ] **Step 2: Run and watch them fail** (`AttributeError: module 'llm_bench_local.vram' has no attribute '_lms'` / unknown command `link`).

- [ ] **Step 3: Implement `_lms` and `set_link` in `vram.py`.**

- [ ] **Step 4: Implement the `link` command.** `off` checks `current_status()` first and refuses without `--force`, naming the run id and that turning LM Link off while a run loads models can strand them. After `on`/`off`, print `set_link`'s message, then the result of `vram.linked_devices()` (machine names, terminal only).

- [ ] **Step 5: Update the refusal in `runner.py`** to end with: "Turn it off with `llm-bench-local link off` and run again." Extend the existing test to assert `link off` appears in the error.

- [ ] **Step 6: Run the new tests, the whole suite, ruff and mypy.** Expected: all pass.

- [ ] **Step 7: Commit.**
```bash
git add llm_bench_local/vram.py llm_bench_local/cli.py llm_bench_local/runner.py tests/test_link_control.py tests/test_one_model_at_a_time.py
git commit -m "feat: llm-bench-local link on|off|status"
```

---

### Task 3: Docs and changelog

**Files:**
- Modify: `CHANGELOG.md` (under `## Unreleased`)
- Modify: `README.md` and `AGENTS.md` only where they name `status`, `release`, `.running.json` or `lms link disable`

- [ ] **Step 1:** `grep -rn "running.json\|link disable\|llm-bench-local status" README.md AGENTS.md docs --include=*.md` (skip dated specs, plans and decision records: they are history). Update live instructions.
- [ ] **Step 2:** Add under `### Fixed`: "`status` showed idle while another run was going. Each run now has its own marker in the private run root, so `status`, `release` and the lamp see every run. Markers written by older versions are not read." Add under `### Added`: "`llm-bench-local link on|off|status` for LM Link; `off` refuses while a run is alive unless `--force`. `release` takes an optional run id."
- [ ] **Step 3:** Run the whole suite, ruff and mypy once more, including `tests/test_tracked_privacy.py`.
- [ ] **Step 4: Commit.**
```bash
git add CHANGELOG.md README.md AGENTS.md
git commit -m "docs: run markers and link control"
```
