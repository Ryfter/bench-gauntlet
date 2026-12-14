import json
import re

import pytest
from typer.testing import CliRunner

from llm_bench_local import errors, vram
from llm_bench_local.cli import app

runner = CliRunner()


@pytest.fixture(autouse=True)
def _no_real_vram(monkeypatch):
    monkeypatch.setattr(vram, "unload_all_local", lambda: [])
    monkeypatch.setattr(vram, "loaded_models", lambda: [])
    monkeypatch.setattr(vram, "load", lambda *a, **k: True)
    monkeypatch.setattr(vram, "unload", lambda *a, **k: True)
    monkeypatch.setattr(vram, "release_after_run", lambda *a, **k: [])


def _write_config(tmp_path):
    cfg = tmp_path / "targets.yaml"
    cfg.write_text(
        "targets:\n"
        "  - {name: box-b, base_url: 'http://127.0.0.1:65000', box: box-b}\n"
        "boxes:\n"
        "  - {id: box-b, hardware: 'RTX 2070 Super laptop', vram_gb: 8, usage_class: broad}\n"
        "models:\n"
        "  - {target: box-b, id: 'gemma3:1b', context: 4096}\n",
        encoding="utf-8",
    )
    return cfg


def _write_battery(tmp_path):
    bdir = tmp_path / "batteries"
    bdir.mkdir()
    (tmp_path / "p.txt").write_text("write a commit message", encoding="utf-8")
    (bdir / "commit.yaml").write_text(
        "capability: commit-msg\n"
        "context_floor: 0\n"
        "cases:\n"
        "  - {id: c1, scoring: conventional-commit, prompt_file: p.txt}\n",
        encoding="utf-8",
    )
    return bdir


def test_run_unreachable_target_writes_scorecard_and_does_not_crash(tmp_path, monkeypatch):
    import llm_bench_local.client as client_mod

    class UnreachableClient:
        def __init__(self, *args, **kwargs):
            pass

        def ping(self):
            return False

        def close(self):
            pass

    monkeypatch.setattr(client_mod, "OpenAIClient", UnreachableClient)
    monkeypatch.chdir(tmp_path)
    private_root = tmp_path / "private-runs"
    monkeypatch.setenv("LLM_BENCH_LOCAL_PRIVATE_RUN_ROOT", str(private_root))
    cfg = _write_config(tmp_path)
    bdir = _write_battery(tmp_path)
    out = tmp_path / "card.json"
    # An unreachable endpoint is an errored cell, but the run still completes.
    result = runner.invoke(app, [
        "run", "--config", str(cfg), "--batteries", str(bdir),
        "--prompts", str(tmp_path), "--out", str(out), "--run-id", "test-run",
        "--no-overlay",
    ])
    assert result.exit_code == 0, result.output
    assert out.exists()
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["run"]["id"] == "test-run"
    assert len(data["cells"]) == 1
    assert data["cells"][0]["errors"] == 1
    assert (private_root / "test-run" / "cells.jsonl").exists()
    assert not (tmp_path / "scorecards" / "test-run").exists()


def _plain(text: str) -> str:
    """Help output is coloured on CI, which splits option names apart."""
    return re.sub(r"\x1b\[[0-9;]*m", "", text)


def test_run_help_lists_planner_option():
    result = runner.invoke(app, ["run", "--help"])
    assert result.exit_code == 0, result.output
    text = _plain(result.output)
    assert "--planner" in text
    assert "sequencer" in text
    assert "toc" in text


def test_run_unknown_planner_exits_nonzero(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, [
        "run", "--planner", "nope", "--no-overlay", "--run-id", "bad-planner",
    ])
    assert result.exit_code != 0
    assert "no such option" not in result.output.lower()
    assert "unknown planner" in result.output.lower()
    assert "sequencer" in result.output


def test_run_planner_defaults_to_sequencer(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = _write_config(tmp_path)
    bdir = _write_battery(tmp_path)
    captured: dict = {}

    def fake_execute_plan(config, batteries, paths, **kwargs):
        captured.update(kwargs)
        paths.ensure()
        return []

    monkeypatch.setattr("llm_bench_local.runner.execute_plan", fake_execute_plan)
    result = runner.invoke(app, [
        "run", "--config", str(cfg), "--batteries", str(bdir),
        "--prompts", str(tmp_path), "--run-id", "default-planner",
        "--no-overlay",
    ])
    assert result.exit_code == 0, result.output
    assert captured.get("planner", "sequencer") == "sequencer"


def test_run_planner_toc_is_passed_through(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = _write_config(tmp_path)
    bdir = _write_battery(tmp_path)
    captured: dict = {}

    def fake_execute_plan(config, batteries, paths, **kwargs):
        captured.update(kwargs)
        paths.ensure()
        return []

    monkeypatch.setattr("llm_bench_local.runner.execute_plan", fake_execute_plan)
    result = runner.invoke(app, [
        "run", "--config", str(cfg), "--batteries", str(bdir),
        "--prompts", str(tmp_path), "--run-id", "toc-planner",
        "--planner", "toc", "--no-overlay",
        "--critical-model", "gemma3:1b",
    ])
    assert result.exit_code == 0, result.output
    assert captured.get("planner") == "toc"
    assert captured.get("critical_models") == ["gemma3:1b"]


def test_themes_command_lists_suites():
    result = runner.invoke(app, ["themes"])
    assert result.exit_code == 0, result.output
    assert "coding" in result.output
    assert "writing" in result.output
    assert "summarization" in result.output
    assert "instruction" in result.output
    assert "judging" in result.output


def test_run_help_lists_theme_option():
    result = runner.invoke(app, ["run", "--help"])
    assert result.exit_code == 0, result.output
    assert "--theme" in _plain(result.output)


def test_run_unknown_theme_exits_nonzero():
    result = runner.invoke(app, ["run", "--theme", "fishing", "--no-overlay"])
    assert result.exit_code != 0
    assert "unknown theme" in result.output.lower()
    assert "coding" in result.output


def test_run_theme_coding_filters_batteries(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = _write_config(tmp_path)
    bdir = tmp_path / "batteries"
    bdir.mkdir()
    (tmp_path / "p.txt").write_text("x", encoding="utf-8")
    (bdir / "code-debug.yaml").write_text(
        "capability: code-debug\ncontext_floor: 0\n"
        "cases:\n  - {id: c1, scoring: exact, expect: x, prompt_file: p.txt}\n",
        encoding="utf-8",
    )
    (bdir / "write-formal.yaml").write_text(
        "capability: write-formal\ncontext_floor: 0\n"
        "cases:\n  - {id: c1, scoring: exact, expect: x, prompt_file: p.txt}\n",
        encoding="utf-8",
    )
    captured: dict = {}

    def fake_execute_plan(config, batteries, paths, **kwargs):
        captured["caps"] = [b.capability for b in batteries]
        paths.ensure()
        return []

    monkeypatch.setattr("llm_bench_local.runner.execute_plan", fake_execute_plan)
    result = runner.invoke(app, [
        "run", "--config", str(cfg), "--batteries", str(bdir),
        "--prompts", str(tmp_path), "--run-id", "theme-coding",
        "--theme", "coding", "--no-overlay",
    ])
    assert result.exit_code == 0, result.output
    assert captured["caps"] == ["code-debug"]
    assert "write-formal" not in captured["caps"]
    assert "coding" in result.output.lower() or "Themes: coding" in result.output


def _suite_fixture(tmp_path, monkeypatch):
    """Config + nine-case battery, with execution replaced by a recorder."""
    monkeypatch.chdir(tmp_path)
    cfg = _write_config(tmp_path)
    bdir = tmp_path / "batteries"
    bdir.mkdir()
    (tmp_path / "p.txt").write_text("x", encoding="utf-8")
    cases = "".join(
        f"  - {{id: c{i}, scoring: exact, expect: x, prompt_file: p.txt}}\n"
        for i in range(9)
    )
    (bdir / "mine.yaml").write_text(
        f"capability: mine\ncontext_floor: 0\ncases:\n{cases}", encoding="utf-8")
    seen: list[int] = []

    def fake_execute_plan(config, batteries, paths, **kwargs):
        seen.append(sum(len(b.cases) for b in batteries))
        paths.ensure()
        return []

    monkeypatch.setattr("llm_bench_local.runner.execute_plan", fake_execute_plan)
    args = ["run", "--config", str(cfg), "--batteries", str(bdir),
            "--prompts", str(tmp_path), "--no-overlay"]
    return args, seen


def test_run_suite_quick_runs_the_sample_and_says_so(tmp_path, monkeypatch):
    args, seen = _suite_fixture(tmp_path, monkeypatch)
    result = runner.invoke(app, [*args, "--run-id", "s1", "--suite", "quick"])
    assert result.exit_code == 0, result.output
    assert seen == [2]
    assert "**suite:** quick" in result.output


def test_run_defaults_to_the_full_suite(tmp_path, monkeypatch):
    args, seen = _suite_fixture(tmp_path, monkeypatch)
    result = runner.invoke(app, [*args, "--run-id", "s2"])
    assert result.exit_code == 0, result.output
    assert seen == [9]


def test_resume_refuses_a_different_suite(tmp_path, monkeypatch):
    """Resume skips finished cells by capability, so a bigger suite would keep
    the small sample's scores and report them as the big run's."""
    args, seen = _suite_fixture(tmp_path, monkeypatch)
    assert runner.invoke(app, [*args, "--run-id", "s3", "--suite", "quick"]).exit_code == 0
    result = runner.invoke(app, [*args, "--resume", "s3"])
    assert result.exit_code == 1, result.output
    assert "quick" in result.output
    assert seen == [2]


def test_run_reports_a_refusal_without_a_traceback(tmp_path, monkeypatch):
    args, _seen = _suite_fixture(tmp_path, monkeypatch)

    def refuse(*a, **k):
        raise errors.LLMBenchError("LM Link is connected to box-b")

    monkeypatch.setattr("llm_bench_local.runner.execute_plan", refuse)
    result = runner.invoke(app, [*args, "--run-id", "linked"])
    assert result.exit_code == 1
    assert "LM Link is connected to box-b" in result.output
