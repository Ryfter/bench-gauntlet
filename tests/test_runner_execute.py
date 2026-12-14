import httpx
import pytest

from llm_bench_local import vram
from llm_bench_local.battery import Battery, Case
from llm_bench_local.config import Box, LLMBenchConfig, ModelProfile, Target
from llm_bench_local.runner import RunPaths, execute_plan, read_completed
from tests.helpers import sse


@pytest.fixture(autouse=True)
def _no_real_vram(monkeypatch):
    monkeypatch.setattr(vram, "unload_all_local", lambda: [])
    monkeypatch.setattr(vram, "loaded_models", lambda: [])
    monkeypatch.setattr(vram, "load", lambda *a, **k: True)
    monkeypatch.setattr(vram, "unload", lambda *a, **k: True)
    monkeypatch.setattr(vram, "release_after_run", lambda *a, **k: [])


def _cfg():
    return LLMBenchConfig(
        targets=[Target(name="box-b", base_url="http://localhost:1", box="box-b")],
        boxes=[Box(id="box-b", hardware="RTX 2070 Super laptop", vram_gb=8, usage_class="broad")],
        models=[ModelProfile(target="box-b", id="gemma3:1b", context=4096)],
    )


def _batteries(tmp_path):
    (tmp_path / "p.txt").write_text("go", encoding="utf-8")
    return [Battery(capability="commit-msg",
                    cases=[Case(id="c1", scoring="conventional-commit", prompt_file="p.txt")])]


def _client_factory(text):
    def make(base_url, api_key=None):
        def handler(request):
            return httpx.Response(200, text=sse(text, completion_tokens=4))
        from llm_bench_local.client import OpenAIClient
        return OpenAIClient(base_url=base_url, transport=httpx.MockTransport(handler))
    return make


def test_execute_plan_runs_all_cells_and_checkpoints(tmp_path):
    paths = RunPaths(tmp_path / "run-1")
    cells = execute_plan(_cfg(), _batteries(tmp_path), paths, base_dir=tmp_path,
                         client_factory=_client_factory("feat: x"))
    assert len(cells) == 1
    assert cells[0].quality == 1.0
    # checkpoint written
    assert read_completed(paths) == {("box-b", "gemma3:1b", 4096, "commit-msg")}


def test_execute_plan_resume_skips_completed(tmp_path):
    paths = RunPaths(tmp_path / "run-2")
    # first run completes the only cell
    execute_plan(_cfg(), _batteries(tmp_path), paths, base_dir=tmp_path,
                 client_factory=_client_factory("feat: x"))
    # second run with a client that would FAIL if called — proves the cell is skipped
    def exploding_factory(base_url, api_key=None):
        def handler(request):
            raise AssertionError("should not be called on resume")
        from llm_bench_local.client import OpenAIClient
        return OpenAIClient(base_url=base_url, transport=httpx.MockTransport(handler))
    cells = execute_plan(_cfg(), _batteries(tmp_path), paths, base_dir=tmp_path,
                         client_factory=exploding_factory, resume=True)
    assert cells == []   # nothing left to do


def test_execute_plan_unreachable_target_continues(tmp_path):
    def dead_factory(base_url, api_key=None):
        def handler(request):
            raise httpx.ConnectError("refused")
        from llm_bench_local.client import OpenAIClient
        return OpenAIClient(base_url=base_url, transport=httpx.MockTransport(handler))
    paths = RunPaths(tmp_path / "run-3")
    cells = execute_plan(_cfg(), _batteries(tmp_path), paths, base_dir=tmp_path,
                         client_factory=dead_factory)
    assert len(cells) == 1
    assert cells[0].errors == 1     # errored, but run produced the cell and did not abort


def test_execute_plan_all_busy_returns_before_any_vram_operation(tmp_path, monkeypatch):
    cfg = _cfg()
    cfg.boxes[0].busy = True
    for name in ("unload_all_local", "loaded_models", "release_after_run"):
        monkeypatch.setattr(vram, name, lambda *a, _name=name, **k: (
            _ for _ in ()).throw(AssertionError(f"VRAM operation {_name} must not run")))
    cells = execute_plan(cfg, _batteries(tmp_path), RunPaths(tmp_path / "busy"),
                         base_dir=tmp_path, client_factory=_client_factory("feat: x"))
    assert cells == []


def test_execute_plan_resume_after_case_rows_without_cell_does_not_duplicate(
        tmp_path, monkeypatch):
    """Crash between case rows and the cell marker must not duplicate evidence."""
    import json

    import llm_bench_local.runner as runner_mod

    paths = RunPaths(tmp_path / "run-crash-window")

    def crash_after_cases(p, cell):
        raise OSError("injected crash after case rows")

    original_append = runner_mod.append_cell
    monkeypatch.setattr(runner_mod, "append_cell", crash_after_cases)
    with pytest.raises(OSError, match="injected crash"):
        execute_plan(_cfg(), _batteries(tmp_path), paths, base_dir=tmp_path,
                     client_factory=_client_factory("feat: x"))

    assert paths.cases.exists()
    before = [json.loads(line) for line in paths.cases.read_text(encoding="utf-8").splitlines()
              if line.strip()]
    assert before
    assert not paths.cells.exists() or not paths.cells.read_text(encoding="utf-8").strip()

    monkeypatch.setattr(runner_mod, "append_cell", original_append)
    cells = execute_plan(_cfg(), _batteries(tmp_path), paths, base_dir=tmp_path,
                         client_factory=_client_factory("feat: x"), resume=True)
    assert len(cells) == 1
    rows = [json.loads(line) for line in paths.cases.read_text(encoding="utf-8").splitlines()
            if line.strip()]
    keys = [(r["model"], r["target"], r["context"], r["capability"], r["case_id"]) for r in rows]
    assert len(keys) == len(set(keys))
    assert len(keys) == 1


def test_execute_plan_load_failure_never_pings_or_infers(tmp_path, monkeypatch):
    monkeypatch.setattr(vram, "unload_all_local", lambda: [])
    monkeypatch.setattr(vram, "loaded_models", lambda: [])
    monkeypatch.setattr(vram, "load", lambda *a, **k: False)
    monkeypatch.setattr(vram, "unload", lambda *a, **k: True)
    monkeypatch.setattr(vram, "release_after_run", lambda *a, **k: [])
    def exploding_factory(*args, **kwargs):
        raise AssertionError("client must not be created after load failure")
    cells = execute_plan(_cfg(), _batteries(tmp_path), RunPaths(tmp_path / "load-fail"),
                         base_dir=tmp_path, client_factory=exploding_factory)
    assert len(cells) == 1
    assert cells[0].quality is None
    assert cells[0].errors == 1
    assert cells[0].failure_modes == {"load_error": 1}


def test_execute_plan_loads_each_target_model_context_profile(tmp_path, monkeypatch):
    cfg = _cfg()
    cfg.models.append(ModelProfile(target="box-b", id="gemma3:1b", context=8192))
    attempts = []

    def fail_load(model, *, context):
        attempts.append((model, context))
        return False

    monkeypatch.setattr(vram, "load", fail_load)

    def exploding_factory(*args, **kwargs):
        raise AssertionError("client must not be created after either load failure")

    cells = execute_plan(
        cfg, _batteries(tmp_path), RunPaths(tmp_path / "profile-load-fail"),
        base_dir=tmp_path, client_factory=exploding_factory,
    )
    assert attempts == [("gemma3:1b", 4096), ("gemma3:1b", 8192)]
    assert [cell.context for cell in cells] == [4096, 8192]
    assert all(cell.failure_modes == {"load_error": 1} for cell in cells)
