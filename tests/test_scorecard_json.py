import json

import pytest

from llm_bench_local import errors
from llm_bench_local.models import Cell, Scorecard
from llm_bench_local.scorecard import assert_no_leak, to_dict, write_json

PRIVATE_IPV6 = "fd00" + "::1"
PRIVATE_HOST_PORT = "workstation" + ":11434"


def _sc() -> Scorecard:
    return Scorecard(
        run={"id": "r1", "date": "2026-06-13", "gauntlet_version": "0.1.0"},
        cells=[Cell(model="gemma3:1b", target="box-b-ollama", box="RTX 2070 Super laptop",
                    context=8192, capability="extract-json", quality=0.9, pass_rate=0.9,
                    cases=10, errors=0)],
    )


def test_private_mode_keeps_target():
    d = to_dict(_sc(), share=False)
    assert d["cells"][0]["target"] == "box-b-ollama"
    assert d["cells"][0]["box"] == "RTX 2070 Super laptop"


def test_share_mode_drops_target_keeps_hardware():
    d = to_dict(_sc(), share=True)
    assert "target" not in d["cells"][0]
    assert d["cells"][0]["box"] == "RTX 2070 Super laptop"


def test_assert_no_leak_rejects_ip():
    with pytest.raises(errors.LLMBenchError):
        assert_no_leak('{"x": "see http://203.0.113.10:11434"}')


def test_assert_no_leak_rejects_bare_ipv4():
    with pytest.raises(errors.LLMBenchError):
        assert_no_leak('{"host": "203.0.113.50"}')


@pytest.mark.parametrize("secret", [PRIVATE_IPV6, PRIVATE_HOST_PORT])
def test_assert_no_leak_rejects_ipv6_and_host_port_without_echoing(secret):
    with pytest.raises(errors.LLMBenchError) as caught:
        assert_no_leak(json.dumps({"host": secret}))
    assert secret not in str(caught.value)


def test_share_mode_redacts_hostname_like_identifiers_in_all_sections():
    sc = _sc().model_copy(deep=True)
    sc.run.id = "workstation"
    sc.cells[0].model = PRIVATE_HOST_PORT
    sc.cells[0].box = "workstation"
    sc.cells[0].judge = PRIVATE_IPV6
    data = to_dict(sc, share=True)
    payload = json.dumps(data)
    for secret in ("workstation", PRIVATE_HOST_PORT, PRIVATE_IPV6):
        assert secret not in payload


def test_assert_no_leak_allows_clean_scorecard():
    assert_no_leak(json.dumps(to_dict(_sc(), share=True)))  # no raise


def test_write_json_round_trips(tmp_path):
    path = tmp_path / "card.json"
    write_json(_sc(), path, share=False)
    loaded = json.loads(path.read_text(encoding="utf-8"))
    assert loaded["run"]["id"] == "r1"
    assert loaded["cells"][0]["model"] == "gemma3:1b"


def test_write_json_crash_before_commit_keeps_prior_snapshot(tmp_path, monkeypatch):
    import os

    path = tmp_path / "card.json"
    write_json(_sc(), path, share=False)
    original = path.read_text(encoding="utf-8")
    sc = _sc()
    sc.run.id = "r2"

    def boom(src, dst, *args, **kwargs):
        raise OSError("injected crash before commit")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError, match="injected crash"):
        write_json(sc, path, share=False)
    assert path.read_text(encoding="utf-8") == original


@pytest.mark.parametrize("model_id", [
    "llama-3.2-1b", "qwen3-coder-30b", "mixtral-8x7b-instruct", "phi-4-mini", "gpt-5.4",
])
def test_share_mode_keeps_plain_model_ids(model_id):
    sc = _sc().model_copy(deep=True)
    sc.cells[0].model = sc.cells[0].judge = model_id
    cell = to_dict(sc, share=True)["cells"][0]
    assert cell["model"] == cell["judge"] == model_id


@pytest.mark.parametrize("name", [
    "workstation", "workstation-99", "llama-box", "llama3.local", "gemma-1b.lan",
    "qwen-30b." + "tail0000.ts.net", "private-host.example.com",
])
def test_share_mode_still_redacts_hostnames_in_model_fields(name):
    sc = _sc().model_copy(deep=True)
    sc.cells[0].model = name
    assert to_dict(sc, share=True)["cells"][0]["model"] == "<redacted>"


def test_share_mode_redacts_model_shaped_names_outside_model_fields():
    sc = _sc().model_copy(deep=True)
    sc.cells[0].box = "llama-3.2-1b"
    assert to_dict(sc, share=True)["cells"][0]["box"] == "<redacted>"
