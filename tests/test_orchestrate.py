"""Tests for orchestration and the compact summary — pure logic, no network."""
import pytest

from gauntlet.config import GauntletConfig, ModelProfile, Target
from gauntlet.models import Cell
from gauntlet.orchestrate import compact_summary, orchestrate


def _cell(cap, model, quality, pass_rate, tps=None, box="RTX 5090"):
    return Cell(capability=cap, model=model, target="t", box=box,
                context=8192, quality=quality, pass_rate=pass_rate,
                tokens_per_s=tps, latency_p50_s=None, errors=0, cases=5)


def test_compact_summary_picks_best_per_capability():
    cells = [
        _cell("code-gen", "gemma3:27b", 1.00, 1.00, tps=25),
        _cell("code-gen", "phi4:14b",   0.80, 0.80, tps=60),
        _cell("commit-msg", "devstral:latest", 1.00, 1.00, tps=22),
        _cell("commit-msg", "phi4:14b",         0.60, 0.60, tps=60),
    ]
    out = compact_summary(cells)
    lines = out.splitlines()
    # header + sep + 2 data rows
    assert len(lines) == 4
    code_row = next(l for l in lines if "code-gen" in l)
    assert "gemma3:27b" in code_row
    commit_row = next(l for l in lines if "commit-msg" in l)
    assert "devstral" in commit_row


def test_compact_summary_excludes_none_quality():
    cells = [
        _cell("code-gen", "good-model", 1.00, 1.00),
        _cell("code-gen", "broken",     None, 0.00),
    ]
    out = compact_summary(cells)
    assert "good-model" in out
    assert "broken" not in out


def test_compact_summary_marks_unscored_caps():
    cells = [
        _cell("code-gen", "m", 1.00, 1.00),
        _cell("summarize-short", "m", None, 0.00),  # all unscored
    ]
    out = compact_summary(cells)
    assert "unscored" in out
    assert "summarize-short" in out


def test_compact_summary_empty():
    assert "no scored" in compact_summary([])


def _one_target() -> GauntletConfig:
    return GauntletConfig(
        targets=[Target(name="box-a", base_url="http://203.0.113.10:1234")],
        models=[ModelProfile(target="box-a", id="gemma3:1b", context=4096)],
    )


def test_orchestrate_empty_fleet_returns_no_cells():
    assert orchestrate(GauntletConfig(), [], "run-1", ".", None) == []


def test_orchestrate_without_callback_reraises(monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError("target failed")

    monkeypatch.setattr("gauntlet.orchestrate.execute_plan", boom)
    with pytest.raises(RuntimeError, match="target failed"):
        orchestrate(_one_target(), [], "run-1", ".", None)


def test_orchestrate_callback_isolates_target_failure(monkeypatch):
    def boom(*_args, **_kwargs):
        raise RuntimeError("target failed")

    monkeypatch.setattr("gauntlet.orchestrate.execute_plan", boom)
    seen: dict[str, object] = {}

    def callback(name: str, n: int, exc: BaseException | None) -> None:
        seen["name"] = name
        seen["exc"] = exc

    cells = orchestrate(_one_target(), [], "run-1", ".", None, progress_cb=callback)
    assert cells == []
    assert seen["name"] == "box-a"
    assert isinstance(seen["exc"], RuntimeError)


def test_compact_summary_tie_breaks_on_model_name():
    tied = [
        _cell("code-gen", "model-z", 1.00, 1.00),
        _cell("code-gen", "model-a", 1.00, 1.00),
    ]
    forward = compact_summary(tied)
    backward = compact_summary(list(reversed(tied)))
    assert "model-a" in forward and "model-z" not in forward
    assert "model-a" in backward and "model-z" not in backward


def test_compact_summary_truncates_long_model_names():
    long_name = "a" * 50
    cells = [_cell("code-gen", long_name, 1.00, 1.00)]
    out = compact_summary(cells)
    assert long_name not in out      # truncated
    assert "a" * 33 in out           # prefix present
