"""HTML dashboard — readable in a browser, no endpoint leaks."""
from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from gauntlet.cli import app
from gauntlet.models import Cell, Scorecard
from gauntlet.dashboard import render_html, write_html


def _sc(**kwargs) -> Scorecard:
    cell = dict(
        model="gemma3:1b", target="box-b-ollama", box="RTX 2070 Super laptop",
        context=8192, capability="extract-json", quality=0.9, pass_rate=0.9,
        tokens_per_s=38.0, cases=10, errors=0,
    )
    cell.update(kwargs.pop("cell", {}))
    return Scorecard(
        run={"id": "r1", "date": "2026-08-23", "gauntlet_version": "0.6.0",
             "themes": ["quick"]},
        cells=[Cell(**cell)],
        **kwargs,
    )


def test_html_has_the_five_axes_and_model():
    html = render_html(_sc())
    for word in ("Quality", "Finishes", "Completeness", "Speed", "Errors"):
        assert word in html
    assert "gemma3:1b" in html
    assert "How to read" in html
    assert "extract-json" in html


def test_share_mode_drops_target_keeps_hardware():
    html = render_html(_sc(), share=True)
    assert "box-b-ollama" not in html
    assert "RTX 2070 Super laptop" in html


def test_write_html_refuses_a_leaked_url(tmp_path):
    from gauntlet import errors
    sc = _sc(cell={"model": "see http://203.0.113.10:11434"})
    with pytest.raises(errors.GauntletError):
        write_html(sc, tmp_path / "nope.html")


def test_cli_dashboard_writes_html(tmp_path):
    src = tmp_path / "card.json"
    src.write_text(json.dumps({
        "run": {"id": "r1", "date": "2026-08-23", "gauntlet_version": "0.6.0"},
        "cells": [{
            "model": "gemma3:1b", "target": "t", "box": "laptop",
            "context": 4096, "capability": "classify", "quality": 1.0,
            "pass_rate": 1.0, "cases": 8, "errors": 0,
        }],
        "context_depth": [], "baseline_gaps": [],
    }), encoding="utf-8")
    out = tmp_path / "card.html"
    result = CliRunner().invoke(app, [
        "dashboard", str(src), "--out", str(out), "--no-open",
    ])
    assert result.exit_code == 0, result.output
    assert out.exists()
    text = out.read_text(encoding="utf-8")
    assert "classify" in text
    assert "Quality" in text
