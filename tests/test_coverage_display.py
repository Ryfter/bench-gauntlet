"""A score always says how many answers it rests on."""
from __future__ import annotations

from typer.testing import CliRunner

from llm_bench_local.cli import app
from llm_bench_local.models import CaseResult, Cell, RunMeta, Scorecard
from llm_bench_local.report_html import render_html
from llm_bench_local.runner import append_cell
from llm_bench_local.scorecard import (
    COVERAGE_WARN,
    aggregate_cell,
    low_coverage_cells,
    quality_with_coverage,
    render_markdown,
    scored_count,
)
from tests.test_cli_run import _write_battery, _write_config

runner = CliRunner()


def _cell(scored: int, total: int, *, score: float = 0.5, model: str = "gemma-4-12b") -> Cell:
    results = [CaseResult(case_id=f"c{i}", method="exact", score=score, passed=score >= 0.5)
               for i in range(scored)]
    results += [CaseResult(case_id=f"u{i}", method="exact", score=None, passed=False,
                           failure_mode="truncated") for i in range(total - scored)]
    return aggregate_cell(model=model, target="t", box="RTX 2070 Super laptop",
                          context=4096, capability="recipes", results=results)


def _scorecard(*cells: Cell) -> Scorecard:
    return Scorecard(run=RunMeta(id="r", date="2026-12-15", gauntlet_version="0"),
                     cells=list(cells))


def test_scored_count_matches_the_results():
    assert scored_count(_cell(24, 70)) == 24
    assert scored_count(_cell(70, 70)) == 70


def test_scored_count_is_none_when_coverage_is_unknown():
    assert scored_count(_cell(1, 1).model_copy(update={"scored_coverage": None})) is None


def test_quality_with_coverage_shows_the_counts():
    assert quality_with_coverage(_cell(24, 70, score=0.81)) == "0.81 (24 of 70 scored) ⚠"
    assert quality_with_coverage(_cell(70, 70, score=0.81)) == "0.81 (70 of 70 scored)"


def test_low_coverage_is_marked_and_the_bar_itself_is_not():
    assert COVERAGE_WARN == 0.8
    assert "⚠" in quality_with_coverage(_cell(79, 100))
    assert "⚠" not in quality_with_coverage(_cell(80, 100))


def test_nothing_scored_still_shows_the_count():
    assert quality_with_coverage(_cell(0, 5)) == "— (0 of 5 scored) ⚠"


def test_unknown_coverage_falls_back_to_plain_quality():
    cell = _cell(1, 1, score=0.5).model_copy(update={"scored_coverage": None})
    assert quality_with_coverage(cell) == "0.50"


def test_low_coverage_cells_lists_only_the_low_ones():
    low, fine = _cell(24, 70), _cell(70, 70, model="other")
    assert low_coverage_cells([fine, low]) == [low]


def test_markdown_report_shows_coverage():
    text = render_markdown(_scorecard(_cell(24, 70)))
    assert "(24 of 70 scored)" in text and "⚠" in text


def test_shared_markdown_report_shows_coverage_too():
    assert "(24 of 70 scored)" in render_markdown(_scorecard(_cell(24, 70)), share=True)


def test_html_report_shows_coverage():
    assert "(24 of 70 scored)" in render_html(_scorecard(_cell(24, 70)))


def test_run_prints_a_coverage_warning(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = _write_config(tmp_path)
    bdir = _write_battery(tmp_path)

    def fake_execute_plan(config, batteries, paths, **kwargs):
        paths.ensure()
        append_cell(paths, _cell(24, 70))
        return [_cell(24, 70)]

    monkeypatch.setattr("llm_bench_local.runner.execute_plan", fake_execute_plan)
    result = runner.invoke(app, [
        "run", "--config", str(cfg), "--batteries", str(bdir), "--prompts", str(tmp_path),
        "--run-id", "coverage-warning", "--no-overlay",
    ])
    assert "warning: gemma-4-12b recipes: only 24 of 70 cases scored (34%)" in result.output
