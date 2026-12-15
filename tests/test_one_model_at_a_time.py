"""One model resident per machine, whichever server holds it."""
from __future__ import annotations

import json
import threading
import time

import httpx
import pytest

from llm_bench_local import errors, orchestrate, vram
from llm_bench_local.battery import Battery, Case
from llm_bench_local.config import Box, LLMBenchConfig, ModelProfile, Target
from llm_bench_local.runner import RunPaths, execute_plan
from tests.helpers import sse


def _config(*targets: tuple[str, str, str, str]) -> LLMBenchConfig:
    """Each target is (name, url, box id, enrich)."""
    return LLMBenchConfig(
        targets=[Target(name=n, base_url=u, box=b, enrich=e) for n, u, b, e in targets],
        boxes=[Box(id=b, hardware="RTX 5090 desktop", vram_gb=32, usage_class="broad")
               for b in dict.fromkeys(t[2] for t in targets)],
        models=[ModelProfile(target=t[0], id=f"{t[0]}-model", context=8192)
                for t in targets],
    )


def test_two_servers_on_one_machine_share_a_group():
    cfg = _config(("lms", "http://localhost:1234", "a", "lmstudio"),
                  ("oll", "http://127.0.0.1:11434", "b", "ollama"),
                  ("far", "http://h:11434", "c", "ollama"))
    assert orchestrate.machine_groups(cfg, ["lms", "oll", "far"]) == [["lms", "oll"], ["far"]]


def test_one_box_reached_by_two_addresses_shares_a_group():
    cfg = _config(("one", "http://h:1234", "a", "lmstudio"),
                  ("two", "http://j:11434", "a", "ollama"))
    assert orchestrate.machine_groups(cfg, ["one", "two"]) == [["one", "two"]]


def test_orchestrate_never_runs_one_machines_servers_together(tmp_path, monkeypatch):
    cfg = _config(("lms", "http://localhost:1234", "a", "lmstudio"),
                  ("oll", "http://localhost:11434", "b", "ollama"))
    lock, running, peak = threading.Lock(), [0], [0]

    def fake_run_target(name, *args):
        with lock:
            running[0] += 1
            peak[0] = max(peak[0], running[0])
        time.sleep(0.05)
        with lock:
            running[0] -= 1
        return name, []

    monkeypatch.setattr(orchestrate, "_run_target", fake_run_target)
    orchestrate.orchestrate(cfg, [], "r", str(tmp_path), None)
    assert peak[0] == 1


@pytest.fixture
def servers(monkeypatch):
    """Fake both runtimes and record what was asked of them."""
    calls: list[tuple] = []
    monkeypatch.setattr(vram, "load", lambda m, **kw: calls.append(("lms-load", m)) or False)
    monkeypatch.setattr(vram, "unload", lambda m: calls.append(("lms-unload", m)) or True)
    monkeypatch.setattr(vram, "unload_all_local", lambda: calls.append(("lms-clear",)) or [])
    monkeypatch.setattr(vram, "loaded_models", lambda: [])
    monkeypatch.setattr(vram, "ollama_loaded", lambda host=None: ["left-over"])
    monkeypatch.setattr(vram, "ollama_stop",
                        lambda m, host=None: calls.append(("ollama-stop", m, host)) or True)
    return calls


def _run(cfg, tmp_path):
    (tmp_path / "p.txt").write_text("go", encoding="utf-8")
    bats = [Battery(capability="classify",
                    cases=[Case(id="c", scoring="exact", expect="x", prompt_file="p.txt")])]

    def factory(url):
        from llm_bench_local.client import OpenAIClient
        return OpenAIClient(base_url=url, transport=httpx.MockTransport(
            lambda request: httpx.Response(200, text=sse("x"))))

    return execute_plan(cfg, bats, RunPaths(tmp_path / "run"), base_dir=tmp_path,
                        client_factory=factory)


def test_ollama_models_are_not_loaded_through_lm_studio(tmp_path, servers):
    cells = _run(_config(("oll", "http://localhost:11434", "a", "ollama")), tmp_path)
    assert [c.quality for c in cells] == [1.0]
    assert not [c for c in servers if c[0] == "lms-load"]


def test_ollama_is_cleared_first_and_each_model_stopped_after(tmp_path, servers):
    _run(_config(("oll", "http://localhost:11434", "a", "ollama")), tmp_path)
    stops = [c for c in servers if c[0] == "ollama-stop"]
    assert stops == [("ollama-stop", "left-over", None), ("ollama-stop", "oll-model", None)]


def test_a_remote_ollama_server_is_addressed_by_its_url(tmp_path, servers):
    _run(_config(("far", "http://h:11434", "a", "ollama")), tmp_path)
    assert ("ollama-stop", "far-model", "http://h:11434") in servers


def test_ollama_ps_output_is_parsed():
    out = ("NAME            ID              SIZE      PROCESSOR    UNTIL\n"
           "gemma3:1b       8648f39daa8f    1.9 GB    100% GPU     4 minutes from now\n")
    assert vram.parse_ollama_ps(out) == ["gemma3:1b"]


# --- remote machines are managed over their own API, and only they are -------

def _remote_run(cfg, tmp_path, requests, **kwargs):
    """Run against a fake LM Studio that already holds someone's model."""
    (tmp_path / "p.txt").write_text("go", encoding="utf-8")
    bats = [Battery(capability="classify",
                    cases=[Case(id="c", scoring="exact", expect="x", prompt_file="p.txt")])]
    held = {"old-model"}

    def handler(request):
        path = request.url.path
        if path == "/v1/chat/completions":
            return httpx.Response(200, text=sse("x"))
        if path == "/api/v1/models":
            return httpx.Response(200, json={"models": [
                {"key": k, "loaded_instances": [{"id": k}]} for k in sorted(held)]})
        if path == "/v1/models":
            return httpx.Response(200, json={"data": []})
        body = json.loads(request.content)
        requests.append((request.url.host, path.rsplit("/", 1)[1], body))
        if path.endswith("/load"):
            held.add(body["model"])
            return httpx.Response(200, json={"instance_id": body["model"], "status": "loaded"})
        held.discard(body["instance_id"])
        return httpx.Response(200, json=body)

    def factory(url):
        from llm_bench_local.client import OpenAIClient
        return OpenAIClient(base_url=url, transport=httpx.MockTransport(handler))

    return execute_plan(cfg, bats, RunPaths(tmp_path / "run"), base_dir=tmp_path,
                        client_factory=factory, **kwargs)


def test_remote_lm_studio_is_emptied_loaded_and_unloaded_over_its_api(tmp_path, servers):
    requests: list = []
    cells = _remote_run(_config(("far", "http://h:1234", "a", "lmstudio")),
                        tmp_path, requests)
    assert [c.quality for c in cells] == [1.0]
    assert requests == [
        ("h", "unload", {"instance_id": "old-model"}),
        ("h", "load", {"model": "far-model", "context_length": 8192}),
        ("h", "unload", {"instance_id": "far-model"}),
    ]
    # Nothing on this machine was touched.
    assert servers == []


def test_a_remote_server_of_unknown_type_is_left_alone(tmp_path, servers):
    requests: list = []
    cfg = _config(("far", "http://h:8000", "a", "lmstudio"))
    cfg.targets[0].enrich = None
    cells = _remote_run(cfg, tmp_path, requests)
    assert [c.quality for c in cells] == [1.0]
    assert requests == [] and servers == []


def test_a_box_marked_busy_mid_run_gets_no_further_models(tmp_path, servers):
    cfg = _config(("far", "http://h:1234", "a", "lmstudio"))
    cfg.models.append(ModelProfile(target="far", id="second", context=8192))
    requests: list = []
    checks = iter([False, True])
    cells = _remote_run(cfg, tmp_path, requests,
                        is_busy=lambda box_id: next(checks))
    assert [c.model for c in cells] == ["far-model"]
    assert [r[2].get("model") for r in requests if r[1] == "load"] == ["far-model"]


def test_busy_is_read_from_the_file_as_it_is_now(tmp_path):
    from llm_bench_local.config import busy_checker
    path = tmp_path / "targets.yaml"
    text = ("targets: [{name: t, base_url: 'http://h:1', box: a}]\n"
            "boxes: [{id: a, hardware: GPU, vram_gb: 8, usage_class: broad, busy: false}]\n")
    path.write_text(text, encoding="utf-8")
    is_busy = busy_checker(str(path))
    assert is_busy("a") is False
    path.write_text(text.replace("busy: false", "busy: true"), encoding="utf-8")
    assert is_busy("a") is True
    path.write_text("targets: [", encoding="utf-8")   # half-saved by an editor
    assert is_busy("a") is True


# --- LM Link puts other machines' models behind one LM Studio ----------------

_LINK = json.dumps({"status": "online", "deviceName": "here", "peers": [
    {"deviceName": "box-b", "status": "connected", "loadedModels": ["m"]},
    {"deviceName": "box-c", "status": "disconnected", "loadedModels": []},
]})


def test_only_connected_link_devices_count():
    assert vram.parse_link_status(_LINK) == ["box-b"]
    assert vram.parse_link_status("LM Link is disabled") == []


@pytest.mark.parametrize("url", ["http://localhost:1234", "http://h:1234"])
def test_lm_studio_run_is_refused_while_machines_are_linked(
        tmp_path, servers, monkeypatch, url):
    monkeypatch.setattr(vram, "linked_devices", lambda: ["box-b"])
    requests: list = []
    with pytest.raises(errors.LLMBenchError, match=r"box-b.*link off"):
        _remote_run(_config(("lms", url, "a", "lmstudio")), tmp_path, requests)
    # Refused before anything was unloaded, anywhere.
    assert requests == [] and servers == []


def test_ollama_runs_while_machines_are_linked(tmp_path, servers, monkeypatch):
    monkeypatch.setattr(vram, "linked_devices", lambda: ["box-b"])
    cells = _run(_config(("oll", "http://localhost:11434", "a", "ollama")), tmp_path)
    assert [c.quality for c in cells] == [1.0]
