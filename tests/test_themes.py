"""Themed benchmark suites — which batteries run together, who won."""
from __future__ import annotations

import pytest

from llm_bench_local.battery import Battery, Case
from llm_bench_local.models import Cell, Scorecard
from llm_bench_local.scorecard import render_markdown
from llm_bench_local.themes import (
    THEMES,
    resolve_themes,
    select_batteries,
    theme_champions,
    theme_for_capability,
)


def _bat(cap: str) -> Battery:
    return Battery(
        capability=cap,
        cases=[Case(id="c1", scoring="exact", expect="x")],
    )


def _cell(model: str, capability: str, quality: float | None, **kwargs) -> Cell:
    return Cell(
        model=model, target="t", box="laptop", context=4096,
        capability=capability, quality=quality,
        pass_rate=quality, cases=1, errors=0, **kwargs,
    )


def test_resolve_themes_default_is_all():
    assert resolve_themes(None) == ["all"]
    assert resolve_themes([]) == ["all"]
    assert resolve_themes(["all"]) == ["all"]


def test_resolve_themes_aliases_and_preserves_order_unique():
    assert resolve_themes(["code", "write", "coding"]) == ["coding", "writing"]
    assert resolve_themes(["summarize", "prompts"]) == ["summarization", "instruction"]


def test_resolve_themes_unknown_raises():
    with pytest.raises(ValueError, match="unknown theme 'fishing'"):
        resolve_themes(["fishing"])


def test_select_batteries_coding_drops_writing():
    bats = [_bat("code-gen"), _bat("write-formal"), _bat("code-debug")]
    out = select_batteries(bats, ["coding"])
    assert [b.capability for b in out] == ["code-gen", "code-debug"]


def test_select_batteries_all_keeps_everything():
    bats = [_bat("code-gen"), _bat("write-formal")]
    assert select_batteries(bats, ["all"]) == bats


def test_select_batteries_unions_repeatable_themes():
    bats = [_bat("code-gen"), _bat("summarize-short"), _bat("write-personal")]
    out = select_batteries(bats, ["coding", "writing"])
    assert [b.capability for b in out] == ["code-gen", "write-personal"]


def test_every_seeded_capability_belongs_to_a_concrete_theme():
    from pathlib import Path

    from llm_bench_local.battery import load_batteries
    bats = load_batteries(Path(__file__).resolve().parents[1] / "batteries")
    covered = {cap for theme in THEMES.values() if theme.id != "all"
               for cap in theme.capabilities}
    missing = {b.capability for b in bats} - covered
    assert missing == set(), f"batteries with no theme: {missing}"


def test_theme_champions_uses_mean_quality_within_theme():
    cells = [
        _cell("small", "code-gen", 0.4),
        _cell("small", "code-debug", 0.6),   # coding mean 0.5
        _cell("big", "code-gen", 0.9),
        _cell("big", "code-debug", 0.7),     # coding mean 0.8
        _cell("small", "write-formal", 0.9),
        _cell("big", "write-formal", 0.2),
        _cell("big", "code-gen", None),      # extra unscored cell ignored
    ]
    champs = {c.theme: c for c in theme_champions(cells)}
    assert champs["coding"].model == "big"
    assert abs(champs["coding"].quality - 0.8) < 1e-9
    assert champs["writing"].model == "small"
    assert abs(champs["writing"].quality - 0.9) < 1e-9
    assert "summarization" not in champs


def test_markdown_report_has_theme_champions_and_sections():
    sc = Scorecard(
        run={"id": "r1", "date": "2026-08-23", "gauntlet_version": "0.6.0",
             "themes": ["coding", "writing"]},
        cells=[
            _cell("small", "code-gen", 0.4),
            _cell("big", "code-gen", 0.9),
            _cell("small", "write-formal", 0.8),
        ],
    )
    md = render_markdown(sc, share=True)
    assert "Theme champions" in md
    assert "coding" in md and "writing" in md
    assert "### Coding" in md
    assert "### Writing" in md
    assert theme_for_capability("code-gen") == "coding"
