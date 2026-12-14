import json

from typer.testing import CliRunner

from llm_bench_local.cli import app

runner = CliRunner()

CARD = {
    "run": {"id": "r1", "date": "2026-06-13", "gauntlet_version": "0.1.0"},
    "cells": [{"model": "gemma3:1b", "target": "box-b-ollama",
               "box": "RTX 2070 Super laptop", "context": 8192,
               "capability": "extract-json", "quality": 0.9, "pass_rate": 0.9,
               "latency_p50_s": 2.0, "tokens_per_s": 38.0, "judge": None,
               "cases": 10, "errors": 0}],
    "context_depth": [], "baseline_gaps": [],
}


def test_report_prints_markdown(tmp_path):
    src = tmp_path / "card.json"
    src.write_text(json.dumps(CARD), encoding="utf-8")
    result = runner.invoke(app, ["report", str(src)])
    assert result.exit_code == 0
    assert "# llm-bench-local scorecard" in result.stdout
    assert "gemma3:1b" in result.stdout


def test_report_share_writes_sanitized_json(tmp_path):
    src = tmp_path / "card.json"
    src.write_text(json.dumps(CARD), encoding="utf-8")
    out = tmp_path / "shared.json"
    result = runner.invoke(app, ["report", str(src), "--share", "--json-out", str(out)])
    assert result.exit_code == 0
    shared = json.loads(out.read_text(encoding="utf-8"))
    assert "target" not in shared["cells"][0]
    assert shared["cells"][0]["box"] == "RTX 2070 Super laptop"


def test_report_html_out(tmp_path):
    CARD_HTML = dict(CARD)
    CARD_HTML["cells"][0].update({
        "prompt_tokens": 500,
        "completion_tokens": 200,
        "ttft_p50_s": 0.2,
    })
    src = tmp_path / "card.json"
    src.write_text(json.dumps(CARD_HTML), encoding="utf-8")
    html_path = tmp_path / "report.html"
    result = runner.invoke(app, ["report", str(src), "--share", "--html-out", str(html_path)])
    assert result.exit_code == 0, result.output
    assert html_path.exists()
    body = html_path.read_text(encoding="utf-8")
    assert "hardware winners" in body.lower()
    assert "box-b-ollama" not in body


def test_report_html_default_suffix(tmp_path):
    src = tmp_path / "card.json"
    src.write_text(json.dumps(CARD), encoding="utf-8")
    result = runner.invoke(app, ["report", str(src), "--html", "--share"])
    assert result.exit_code == 0
    html_path = tmp_path / "card.html"
    assert html_path.exists()
