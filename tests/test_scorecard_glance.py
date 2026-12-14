"""At-a-glance model cards: quality, finishes, completeness, speed, errors."""
from llm_bench_local.models import Cell, InstructionDelta, RunMeta, Scorecard
from llm_bench_local.scorecard import glance_models, render_markdown


def _cell(**kwargs) -> Cell:
    defaults = dict(
        model="gemma", target="t", box="laptop", context=4096,
        capability="classify", quality=1.0, pass_rate=1.0,
        tokens_per_s=40.0, ttft_p50_s=0.2, cases=8, errors=0,
    )
    defaults.update(kwargs)
    return Cell(**defaults)


def test_glance_rolls_cells_up_per_model():
    cells = [
        _cell(capability="classify", quality=1.0, pass_rate=1.0, cases=8, errors=0, tokens_per_s=50),
        _cell(capability="reasoning", quality=0.5, pass_rate=0.5, cases=8, errors=0, tokens_per_s=30),
        _cell(model="other", quality=0.1, pass_rate=0.1, cases=4, errors=0, tokens_per_s=10),
    ]
    by_model = {g.model: g for g in glance_models(cells)}
    g = by_model["gemma"]
    assert g.cases == 16
    assert g.errors == 0
    assert abs(g.quality - 0.75) < 1e-9          # (8*1 + 8*0.5) / 16
    assert abs(g.pass_rate - 0.75) < 1e-9
    assert g.completeness == 1.0
    assert abs(g.tokens_per_s - 40.0) < 1e-9     # (8*50 + 8*30) / 16


def test_glance_completeness_drops_on_errors_and_null_is_not_zero():
    cells = [
        _cell(quality=None, pass_rate=None, cases=10, errors=10, tokens_per_s=None),
        _cell(model="ok", quality=1.0, pass_rate=1.0, cases=5, errors=0),
    ]
    by_model = {g.model: g for g in glance_models(cells)}
    dead = by_model["gemma"]
    assert dead.quality is None
    assert dead.completeness == 0.0
    assert dead.errors == 10
    assert by_model["ok"].completeness == 1.0


def test_markdown_at_a_glance_explains_the_axes():
    md = render_markdown(Scorecard(
        run={"id": "demo", "date": "2026-08-23", "gauntlet_version": "0.6.0"},
        cells=[
            _cell(model="llama-3.2-1b", quality=0.6, pass_rate=0.5, tokens_per_s=80, cases=10, errors=0),
            _cell(model="qwen2.5-7b", quality=0.95, pass_rate=0.9, tokens_per_s=12, cases=10, errors=1),
        ],
    ), share=True)
    assert "## At a glance" in md
    assert "Quality" in md and "Finishes" in md and "Completeness" in md
    assert "Speed" in md and "Errors" in md
    assert "llama-3.2-1b" in md and "qwen2.5-7b" in md
    assert "How to read" in md
    assert "Rankings" in md
    assert "not* a zero" in md or "not a zero" in md


def test_share_redacts_the_glance_theme_and_instruction_sections():
    private = "studio-tower.lan"
    delta = InstructionDelta(model=private, capability="prompt-lab", task="t",
                             compared_arm="few_shot", baseline_quality=0.0,
                             arm_quality=1.0, delta=1.0, n_paired=1,
                             read="scaffolding_recovers")
    cell = Cell(model=private, target="t", box="RTX 5090 desktop", context=8192,
                capability="prompt-lab", quality=0.5, pass_rate=0.5, tokens_per_s=10.0,
                ttft_p50_s=0.1, latency_p50_s=1.0, cases=2, errors=0,
                instruction_deltas=[delta])
    card = Scorecard(run=RunMeta(id="r", date="2026-12-12", gauntlet_version="0"),
                     cells=[cell])
    assert private in render_markdown(card)
    assert private not in render_markdown(card, share=True)
    two = card.model_copy(update={"cells": [
        cell, cell.model_copy(update={"model": "attic-box.lan"})]})
    shared = render_markdown(two, share=True)
    assert "### <redacted 1>" in shared and "### <redacted 2>" in shared
