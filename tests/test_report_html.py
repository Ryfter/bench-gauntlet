import re

import pytest

from gauntlet import errors
from gauntlet.models import Cell, Scorecard
from gauntlet.report_html import render_html, write_html
from gauntlet.scorecard import assert_no_leak


def _sc(**kwargs) -> Scorecard:
    base_cell = dict(
        model="gemma3:1b",
        target="box-b-ollama",
        box="RTX 2070 Super laptop",
        context=8192,
        capability="extract-json",
        quality=0.91,
        pass_rate=0.86,
        latency_p50_s=2.1,
        tokens_per_s=38.0,
        ttft_p50_s=0.4,
        prompt_tokens=1200,
        completion_tokens=400,
        cases=4,
        errors=0,
    )
    base_cell.update(kwargs)
    return Scorecard(
        run={"id": "r1", "date": "2026-06-13", "gauntlet_version": "0.6.0"},
        cells=[Cell(**base_cell)],
    )


def test_html_includes_champions_and_calculator():
    html = render_html(_sc(), share=True)
    assert "<!DOCTYPE html>" in html
    assert "hardware winners" in html.lower()
    assert "Monthly local vs cloud" in html
    assert "gauntlet-data" in html
    assert "gemma3:1b" in html
    assert "function recalc" in html
    assert "cdn" not in html.lower() or "no external" in html.lower()


def test_html_share_omits_target_column():
    html = render_html(_sc(), share=True)
    assert "box-b-ollama" not in html


def test_html_private_includes_target_in_table():
    html = render_html(_sc(), share=False)
    assert "box-b-ollama" in html


def test_html_leak_guard_rejects_ip(tmp_path):
    sc = _sc(box="http://203.0.113.99 bad")
    with pytest.raises(errors.GauntletError):
        write_html(sc, tmp_path / "x.html", share=True)


def test_write_html_passes_leak_guard(tmp_path):
    path = tmp_path / "card.html"
    write_html(_sc(), path, share=True)
    text = path.read_text(encoding="utf-8")
    assert_no_leak(text)
    assert re.search(r"<html", text, re.I)


def test_embedded_json_escapes_script_breakout():
    sc = _sc(model="safe</script>name")
    html = render_html(sc, share=True)
    assert "</script>name" not in html
    assert "safe" in html