import json

import pytest
from typer.testing import CliRunner

from llm_bench_local import vram
from llm_bench_local.cli import app

runner = CliRunner()


@pytest.fixture(autouse=True)
def _no_real_vram(monkeypatch, tmp_path):
    monkeypatch.setattr(vram, "unload_all_local", lambda: [])
    monkeypatch.setattr(vram, "loaded_models", lambda: [])
    monkeypatch.setattr(vram, "load", lambda *a, **k: True)
    monkeypatch.setattr(vram, "unload", lambda *a, **k: True)
    monkeypatch.setattr(vram, "release_after_run", lambda *a, **k: [])
    monkeypatch.setenv("LLM_BENCH_LOCAL_PRIVATE_RUN_ROOT", str(tmp_path / "private-runs"))


def _write_config(tmp_path):
    cfg = tmp_path / "targets.yaml"
    cfg.write_text(
        "targets:\n"
        "  - {name: box-b, base_url: 'http://127.0.0.1:65001', box: box-b}\n"
        "boxes:\n"
        "  - {id: box-b, hardware: 'RTX 2070 Super laptop', vram_gb: 8, usage_class: broad}\n"
        "models:\n"
        "  - {target: box-b, id: 'gemma3:1b', context: 4096}\n",
        encoding="utf-8",
    )
    return cfg


def _write_batteries(tmp_path):
    bdir = tmp_path / "batteries"
    bdir.mkdir()
    (tmp_path / "p.txt").write_text("prompt", encoding="utf-8")
    for cap in ("commit-msg", "extract-json", "reasoning"):
        (bdir / f"{cap}.yaml").write_text(
            f"capability: {cap}\ncontext_floor: 0\n"
            f"cases:\n  - {{id: c1, scoring: exact, expect: ok, prompt_file: p.txt}}\n"
            f"  - {{id: c2, scoring: exact, expect: ok, prompt_file: p.txt}}\n",
            encoding="utf-8",
        )
    return bdir


class _UnreachableClient:
    def __init__(self, *args, **kwargs):
        pass

    def ping(self):
        return False

    def close(self):
        pass


def test_run_smoke_limits_batteries_and_cases(tmp_path, monkeypatch):
    import llm_bench_local.client as client_mod

    monkeypatch.setattr(client_mod, "OpenAIClient", _UnreachableClient)
    monkeypatch.chdir(tmp_path)
    cfg = _write_config(tmp_path)
    bdir = _write_batteries(tmp_path)
    out = tmp_path / "card.json"
    result = runner.invoke(app, [
        "run", "--smoke", "--config", str(cfg), "--batteries", str(bdir),
        "--prompts", str(tmp_path), "--out", str(out), "--run-id", "smoke-run",
        "--no-overlay",
    ])
    assert result.exit_code == 0, result.output
    assert "Smoke mode:" in result.stdout
    data = json.loads(out.read_text(encoding="utf-8"))
    # commit-msg + extract-json only, one case each -> at most 2 cells
    assert len(data["cells"]) <= 2
    caps = {c["capability"] for c in data["cells"]}
    assert caps.issubset({"commit-msg", "extract-json"})
    for c in data["cells"]:
        assert c["cases"] == 1
