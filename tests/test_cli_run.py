import json

from typer.testing import CliRunner

from gauntlet.cli import app

runner = CliRunner()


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
    monkeypatch.chdir(tmp_path)
    cfg = _write_config(tmp_path)
    bdir = _write_battery(tmp_path)
    out = tmp_path / "card.json"
    # 127.0.0.1:65000 is closed -> Unreachable -> errored cell, run still completes.
    result = runner.invoke(app, [
        "run", "--config", str(cfg), "--batteries", str(bdir),
        "--prompts", str(tmp_path), "--out", str(out), "--run-id", "test-run",
    ])
    assert result.exit_code == 0, result.output
    assert out.exists()
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["run"]["id"] == "test-run"
    assert len(data["cells"]) == 1
    assert data["cells"][0]["errors"] == 1


def test_run_help_lists_planner_option():
    result = runner.invoke(app, ["run", "--help"])
    assert result.exit_code == 0, result.output
    assert "--planner" in result.output
    assert "sequencer" in result.output
    assert "toc" in result.output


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

    monkeypatch.setattr("gauntlet.runner.execute_plan", fake_execute_plan)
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

    monkeypatch.setattr("gauntlet.runner.execute_plan", fake_execute_plan)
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
    assert "quick" in result.output


def test_run_help_lists_theme_option():
    result = runner.invoke(app, ["run", "--help"])
    assert result.exit_code == 0, result.output
    assert "--theme" in result.output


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

    monkeypatch.setattr("gauntlet.runner.execute_plan", fake_execute_plan)
    result = runner.invoke(app, [
        "run", "--config", str(cfg), "--batteries", str(bdir),
        "--prompts", str(tmp_path), "--run-id", "theme-coding",
        "--theme", "coding", "--no-overlay",
    ])
    assert result.exit_code == 0, result.output
    assert captured["caps"] == ["code-debug"]
    assert "write-formal" not in captured["caps"]
    assert "coding" in result.output.lower() or "Themes: coding" in result.output
