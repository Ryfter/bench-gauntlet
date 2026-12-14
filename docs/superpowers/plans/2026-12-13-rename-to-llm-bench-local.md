# Rename to llm-bench-local Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rename bench-gauntlet to llm-bench-local, matching asr-bench and ocr-bench, without losing run history or breaking an existing setup.

**Architecture:** Move the `gauntlet` package to `llm_bench_local` in one mechanical commit, then add read-only fallbacks for the old settings, run folder and command in small tested commits. Released as v0.8.0.

**Tech Stack:** Python 3.12+, Typer, Pydantic, hatchling, pytest, ruff, mypy, `gh`.

**Spec:** the Decisions section below.

## Decisions

| Thing | Old | New |
|---|---|---|
| Repository | `bench-gauntlet` | `llm-bench-local` |
| Command | `gauntlet` | `llm-bench-local` (`gauntlet` stays as an alias) |
| Package | `gauntlet` | `llm_bench_local` |
| Distribution name | `bench-gauntlet` | `llm-bench-local` |
| Classes | `GauntletConfig`, `GauntletError` | `LLMBenchConfig`, `LLMBenchError` |
| Environment variables | `GAUNTLET_*` | `LLM_BENCH_LOCAL_*` (old still read) |
| Settings folder | `gauntlet/` | `llm-bench-local/` (old still read) |
| Run history | `bench-gauntlet/runs` | `llm-bench-local/runs` (old runs resume in place) |
| Version | 0.7.0 | 0.8.0 |

- **One name everywhere:** repository, command, package, variables and folders. Plain `llm-bench` is taken on PyPI by another benchmarking tool.
- **"Gauntlet" stays as the name of the full stress run:** `--suite gauntlet` means `full`.
- **Not renamed:** the `gauntlet_version` field (scorecard contract; old scorecards and routers read it), the `GAUNTLET-CANARY-` marker and its seed string (every code case is generated with it), dated documents and past changelog entries.
- No file is moved or deleted from anyone's settings or run folders.

## Global Constraints

- Privacy (hard rule): no IP addresses, hostnames, logins or endpoints in any tracked file.
- `llm_bench_local/client.py` is the only component that performs HTTP.
- CI runs `pytest`, `ruff check llm_bench_local tests` and `mypy llm_bench_local tests` on Linux and Windows, Python 3.12 and 3.13.
- Branch off `master`, merge by PR. Stage named paths only.
- Tests must never write to a real run folder or read a real settings file.

## Review Focus

- A user resumes a run started under the old name: it continues in the old folder and does not start again (Task 3).
- A user still exports `GAUNTLET_CONFIG` or `GAUNTLET_API_KEY`: it is honored; the new name wins when both are set (Task 2).
- The settings file exists only in the old `gauntlet/` folder: it is found (Task 3).
- `GAUNTLET_PRIVATE_RUN_ROOT` points elsewhere: only that folder is used, with no fallback (Task 3).
- A scheduled job still calls `gauntlet`: it runs (Task 1).

---

### Task 0: Start gate

- [ ] **Step 1: All other work on this code is merged.** The recipes battery edits `battery.py`, `models.py`, `runner.py`, `scorecard.py`, `scoring/__init__.py` and `suites.py`; renaming first would conflict with all of it.

Run: `git fetch && gh pr list --state open && git worktree list`, and `git status` in every other clone.
Expected: no open PRs, no uncommitted work.

- [ ] **Step 2: No benchmark is running or half finished** on any machine (`gauntlet status`).

- [ ] **Step 3:** `git switch -c rename/llm-bench-local origin/master`

### Task 1: Package, command and distribution name

**Files:**
- Move: `gauntlet/` to `llm_bench_local/` (`git mv`)
- Modify: `pyproject.toml`, `.github/workflows/ci.yml`, every import in `llm_bench_local/`, `tests/`, `scripts/`
- Test: `tests/test_smoke.py`

**Interfaces:**
- Produces: package `llm_bench_local`; `llm_bench_local.errors.LLMBenchError`; `llm_bench_local.config.LLMBenchConfig`.

- [ ] **Step 1: Write the failing test**

```python
import tomllib
from pathlib import Path

import llm_bench_local


def test_distribution_and_command_names():
    project = tomllib.loads(Path("pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["name"] == "llm-bench-local"
    assert project["scripts"] == {
        "llm-bench-local": "llm_bench_local.cli:app",
        "gauntlet": "llm_bench_local.cli:app",
    }
    assert llm_bench_local.__version__ == "0.8.0"
```

- [ ] **Step 2:** `pytest tests/test_smoke.py` — expected FAIL, `No module named 'llm_bench_local'`.
- [ ] **Step 3:** `git mv gauntlet llm_bench_local`; replace `from gauntlet`, `import gauntlet`, `gauntlet.` module references and the two class names; update the wheel `packages`, ruff per-file ignores, mypy overrides, both scripts and the CI paths; set the version in `pyproject.toml` and `llm_bench_local/__init__.py`.
- [ ] **Step 4:** `pip install -e ".[dev]" && pytest && ruff check llm_bench_local tests && mypy llm_bench_local tests` — expected: all pass, at least 967 tests.
- [ ] **Step 5:** Commit `refactor!: rename package and command to llm-bench-local`.

### Task 2: Environment variables

**Files:**
- Create: `llm_bench_local/legacy.py`
- Modify: `llm_bench_local/cli.py`, `config.py`, `runner.py`, `vram.py`, `tests/conftest.py`
- Test: `tests/test_legacy_names.py`

**Interfaces:**
- Produces: `legacy.env(name: str) -> str | None`, returning `LLM_BENCH_LOCAL_<name>`, else `GAUNTLET_<name>`, else `None`. An empty value counts as unset.

Applies to `CONFIG`, `API_KEY`, `FRONTIER_API_KEY`, `LMS_DEVICE`, `PRIVATE_RUN_ROOT`. The `LIVE_*` test switches are renamed with no fallback.

- [ ] **Step 1: Write the failing test**

```python
import pytest

from llm_bench_local import legacy


@pytest.mark.parametrize(
    ("new", "old", "expected"),
    [("n", None, "n"), (None, "o", "o"), ("n", "o", "n"), ("", "o", "o"), (None, None, None)],
)
def test_env_prefers_the_new_name(monkeypatch, new, old, expected):
    for var, value in (("LLM_BENCH_LOCAL_API_KEY", new), ("GAUNTLET_API_KEY", old)):
        if value is None:
            monkeypatch.delenv(var, raising=False)
        else:
            monkeypatch.setenv(var, value)
    assert legacy.env("API_KEY") == expected
```

- [ ] **Step 2:** Run it — expected FAIL, `cannot import name 'legacy'`.
- [ ] **Step 3:** Implement `env`, use it at every read, and name the new variable in messages and help. In `tests/conftest.py`, set `LLM_BENCH_LOCAL_PRIVATE_RUN_ROOT` to the temporary folder **and** delete `GAUNTLET_PRIVATE_RUN_ROOT`.
- [ ] **Step 4:** `pytest` — expected: all pass.
- [ ] **Step 5:** Commit `feat: read LLM_BENCH_LOCAL_ variables, keep GAUNTLET_ as fallback`.

### Task 3: Settings folder and run history

**Files:**
- Modify: `llm_bench_local/config.py` (`_user_config_dir`, `config_path`), `llm_bench_local/runner.py` (`private_run_root`, `RunPaths.for_run_id`)
- Test: `tests/test_legacy_names.py`

**Interfaces:**
- Produces: `config._user_config_dir(name: str = "llm-bench-local") -> Path`; `runner.private_run_root()` ending in `llm-bench-local/runs`; `runner.legacy_run_root() -> Path | None`, `None` when the run folder is set by environment variable.
- `for_run_id` uses the old folder only when `private_root` is not given, the run exists there and not in the new one. Confinement then applies to that folder.

- [ ] **Step 1: Write the failing tests** (add to the file from Task 2)

```python
from llm_bench_local import config, runner


@pytest.fixture
def two_roots(tmp_path, monkeypatch):
    new, old = tmp_path / "new", tmp_path / "old"
    monkeypatch.setattr(runner, "private_run_root", lambda: new)
    monkeypatch.setattr(runner, "legacy_run_root", lambda: old)
    return new, old


def test_old_run_resumes_in_place(two_roots):
    _, old = two_roots
    (old / "r1").mkdir(parents=True)
    assert runner.RunPaths.for_run_id("r1").root == old / "r1"


def test_new_run_uses_the_new_folder(two_roots):
    new, _ = two_roots
    assert runner.RunPaths.for_run_id("r2").root == new / "r2"


def test_new_folder_wins_when_both_have_the_run(two_roots):
    new, old = two_roots
    (old / "r3").mkdir(parents=True)
    (new / "r3").mkdir(parents=True)
    assert runner.RunPaths.for_run_id("r3").root == new / "r3"


def test_explicit_run_folder_disables_the_fallback(tmp_path, monkeypatch):
    monkeypatch.setenv("GAUNTLET_PRIVATE_RUN_ROOT", str(tmp_path))
    monkeypatch.delenv("LLM_BENCH_LOCAL_PRIVATE_RUN_ROOT", raising=False)
    assert runner.private_run_root() == tmp_path
    assert runner.legacy_run_root() is None


def test_old_settings_file_is_found(tmp_path, monkeypatch):
    monkeypatch.delenv("LLM_BENCH_LOCAL_CONFIG", raising=False)
    monkeypatch.delenv("GAUNTLET_CONFIG", raising=False)
    monkeypatch.setattr(config, "_user_config_dir", lambda name="llm-bench-local": tmp_path / name)
    old = tmp_path / "gauntlet" / "targets.yaml"
    old.parent.mkdir()
    old.write_text("", encoding="utf-8")
    assert config.config_path() == old
```

- [ ] **Step 2:** Run — expected FAIL, `runner` has no `legacy_run_root`.
- [ ] **Step 3:** Implement. Order for settings: `--config`, the variable, new folder, old folder, `./targets.yaml`.
- [ ] **Step 4:** `pytest` — expected: all pass.
- [ ] **Step 5:** Commit `feat: find settings and runs saved under the old name`.

### Task 4: What the user sees

**Files:**
- Modify: `llm_bench_local/suites.py` (`resolve_suite`), `cli.py`, `scorecard.py`, `report_html.py`, `scoring/execute.py` (temp folder prefix only)
- Test: `tests/test_suites.py`, existing report tests

- [ ] **Step 1: Write the failing test**

```python
from llm_bench_local.suites import resolve_suite


def test_gauntlet_means_the_full_run():
    assert resolve_suite("gauntlet") == "full"
```

- [ ] **Step 2:** Run — expected FAIL, `unknown suite 'gauntlet'`.
- [ ] **Step 3:** Add the alias in `resolve_suite`, so the run records `full` and resumes either way. Replace the tool name in help text, resume hints, report headings, the HTML data element id and the temp folder prefix. Keep `gauntlet_version` and the canary strings.
- [ ] **Step 4:** `pytest` — expected: all pass, including `tests/test_case_validation.py`.
- [ ] **Step 5:** Commit `feat: llm-bench-local wording; --suite gauntlet for the full run`.

### Task 5: Documents and scripts

**Files:**
- Modify: `README.md`, `AGENTS.md`, `GEMINI.md`, `.cursorrules`, `.github/copilot-instructions.md`, `batteries/README.md`, `docs/scorecard-consumption.md`, `targets.example.yaml`, `scripts/night-run.sh`, `scripts/night-run.ps1`, `scripts/battery-authoring/`, `CHANGELOG.md`

- [ ] **Step 1:** Update names, commands and paths. In the README, say the tool was formerly bench-gauntlet and list what still works under the old names.
- [ ] **Step 2:** Add the v0.8.0 changelog entry: the Decisions table, and that `python -m gauntlet` no longer works.
- [ ] **Step 3:** Verify: `git grep -niI gauntlet -- . ':!docs' ':!cases' ':!CHANGELOG.md'`. Expected: only the alias, the fallbacks and their tests, `gauntlet_version`, the canary strings and "formerly" or full-run wording.
- [ ] **Step 4:** `pytest` (includes the privacy guard) — expected: all pass.
- [ ] **Step 5:** Commit `docs: rename to llm-bench-local`, push, open the PR, wait for CI on all four jobs, merge.

### Task 6: GitHub and each machine (after the merge)

- [ ] **Step 1:** `gh repo rename llm-bench-local --yes`, then `git remote set-url origin https://github.com/Ryfter/llm-bench-local.git`. GitHub redirects old links as long as no new `bench-gauntlet` repository is created.
- [ ] **Step 2:** Build from a clean export of `master` and publish release v0.8.0. If PyPI publishing is wanted, the pending publisher must say project `llm-bench-local`, repository `llm-bench-local`.
- [ ] **Step 3:** Rename the local folder and recreate `.venv` (it stores absolute paths). Move any agent memory keyed to the old folder path.
- [ ] **Step 4:** On each other machine: update the remote, reinstall, repoint scheduled jobs, run `llm-bench-local status`.
- [ ] **Step 5:** Confirm old history resumes: `llm-bench-local run --resume <an old run id>` reports its cells as already done.
- [ ] **Step 6:** Update anything outside this repository that refers to the old name (dashboards, registries, API key names).
