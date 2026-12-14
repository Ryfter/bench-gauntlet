"""ToC adapter + execute_plan smoke — mock boxes only, no live inference.

Box ids and hardware labels only; no IPs or hostnames.
"""
from __future__ import annotations

import httpx
import pytest

from llm_bench_local.battery import Battery, Case
from llm_bench_local.config import Box, LLMBenchConfig, ModelProfile, Target
from llm_bench_local.runner import RunPaths, execute_plan
from llm_bench_local.sequencer import PlannedCell, SequencePlan
from llm_bench_local.toc_adapter import box_to_toc, plan_toc_run, planned_cell_to_toc
from tests.helpers import sse


def _box(**kwargs) -> Box:
    defaults = dict(id="box-b", hardware="RTX 2070 Super laptop", vram_gb=8.0,
                    usage_class="tight", busy=False)
    defaults.update(kwargs)
    return Box(**defaults)


def _planned(**kwargs) -> PlannedCell:
    defaults = dict(target="t-b", model="gemma3:1b", context=4096,
                    capability="commit-msg", box_id="box-b",
                    box_hardware="RTX 2070 Super laptop")
    defaults.update(kwargs)
    return PlannedCell(**defaults)


def _two_box_cfg(*, busy_a: bool = False) -> LLMBenchConfig:
    return LLMBenchConfig(
        targets=[
            Target(name="t-a", base_url="http://h:1", box="box-a"),
            Target(name="t-b", base_url="http://j:1", box="box-b"),
        ],
        boxes=[
            Box(id="box-a", hardware="RTX 5090 desktop", vram_gb=32,
                usage_class="broad", busy=busy_a),
            Box(id="box-b", hardware="RTX 2070 Super laptop", vram_gb=24,
                usage_class="tight"),
        ],
        models=[
            ModelProfile(target="t-a", id="big", context=8192),
            ModelProfile(target="t-b", id="small-a", context=2048),
            ModelProfile(target="t-b", id="small-b", context=2048),
        ],
    )


def _batteries():
    return [Battery(capability="commit-msg",
                    cases=[Case(id="c1", scoring="conventional-commit",
                                prompt_file="p.txt")])]


def _client_factory(tracker: list[str] | None = None, text: str = "feat: x"):
    def make(base_url, api_key=None):
        if tracker is not None:
            tracker.append(base_url)

        def handler(request):
            return httpx.Response(200, text=sse(text, completion_tokens=4))

        from llm_bench_local.client import OpenAIClient
        return OpenAIClient(base_url=base_url, transport=httpx.MockTransport(handler))
    return make


# --- adapter round-trip -------------------------------------------------------

def test_box_to_toc_copies_scheduler_fields_drops_hardware():
    box = _box(id="box-a", vram_gb=32.0, usage_class="broad", busy=True,
               hardware="RTX 5090 desktop")
    toc = box_to_toc(box)
    assert toc.id == "box-a"
    assert toc.vram_gb == 32.0
    assert toc.usage_class == "broad"
    assert toc.busy is True
    assert not hasattr(toc, "hardware")


def test_planned_cell_to_toc_maps_capability_to_battery():
    cell = _planned(capability="code-gen", model="qwen2.5:7b", context=8192)
    toc = planned_cell_to_toc(cell)
    assert toc.battery == "code-gen"
    assert toc.model == "qwen2.5:7b"
    assert toc.context == 8192
    assert toc.box_id == "box-b"
    assert toc.critical is False
    assert toc.vram_gb is None


def test_planned_cell_to_toc_carries_footprint_and_critical():
    cell = _planned(capability="code-gen")
    toc = planned_cell_to_toc(cell, footprint=6.5, critical=True)
    assert toc.vram_gb == 6.5
    assert toc.critical is True
    assert toc.battery == "code-gen"


# --- plan_toc_run maps back to SequencePlan -----------------------------------

def test_plan_toc_run_busy_box_defers_affinity_cells():
    cfg = _two_box_cfg(busy_a=True)
    plan = plan_toc_run(cfg, _batteries())
    assert isinstance(plan, SequencePlan)
    deferred_models = {c.model for c in plan.deferred}
    scheduled_models = {c.model for g in plan.groups for c in g.cells}
    assert "big" in deferred_models
    assert "big" not in scheduled_models
    assert all(c.deferred for c in plan.deferred if c.model == "big")
    assert any("busy" in c.defer_reason for c in plan.deferred)
    assert {"small-a", "small-b"} <= scheduled_models


def test_plan_toc_run_tight_box_packs_cheap_cells():
    cfg = _two_box_cfg(busy_a=True)
    footprints = {"small-a": 3_000_000_000, "small-b": 4_000_000_000}
    plan = plan_toc_run(cfg, _batteries(), footprints=footprints)
    tight_groups = [g for g in plan.groups if g.box_id == "box-b"]
    assert len(tight_groups) == 1
    packed = tight_groups[0]
    assert packed.exclusive is False
    assert {p[1] for p in packed.profiles} == {"small-a", "small-b"}
    assert {c.model for c in packed.cells} == {"small-a", "small-b"}


def test_plan_toc_run_does_not_reassign_across_boxes():
    """Affinity stays on the configured box — a model is not sent to a
    target that does not host it."""
    cfg = _two_box_cfg(busy_a=False)
    plan = plan_toc_run(cfg, _batteries())
    for group in plan.groups:
        for cell in group.cells:
            assert cell.box_id == group.box_id
            if cell.model == "big":
                assert cell.box_id == "box-a"
                assert cell.target == "t-a"
            else:
                assert cell.box_id == "box-b"
                assert cell.target == "t-b"


def test_plan_toc_run_marks_code_gen_at_highest_context_critical():
    cfg = LLMBenchConfig(
        targets=[Target(name="t", base_url="http://t:1", box="box-a")],
        boxes=[Box(id="box-a", hardware="RTX 5090 desktop", vram_gb=32,
                   usage_class="broad")],
        models=[
            ModelProfile(target="t", id="m-low", context=4096),
            ModelProfile(target="t", id="m-high", context=8192),
        ],
    )
    bats = [
        Battery(capability="code-gen",
                cases=[Case(id="c1", scoring="exact", expect="x", prompt_file="p.txt")]),
        Battery(capability="commit-msg",
                cases=[Case(id="c2", scoring="conventional-commit", prompt_file="p.txt")]),
    ]
    plan = plan_toc_run(cfg, bats)
    # Highest-context code-gen is first (critical → exclusive on strongest).
    first = plan.groups[0].cells[0]
    assert first.model == "m-high"
    assert first.capability == "code-gen"


def test_plan_toc_run_critical_models_flag_pins_named_model_first():
    cfg = _two_box_cfg(busy_a=False)
    plan = plan_toc_run(cfg, _batteries(), critical_models=["small-a"])
    first_models = [c.model for c in plan.groups[0].cells]
    assert "small-a" in first_models


# --- execute_plan smoke (mock HTTP, two boxes) --------------------------------

def test_execute_plan_toc_busy_box_skips_and_runs_the_other(tmp_path):
    (tmp_path / "p.txt").write_text("go", encoding="utf-8")
    called: list[str] = []
    paths = RunPaths(tmp_path / "run-toc-busy")
    cells = execute_plan(
        _two_box_cfg(busy_a=True), _batteries(), paths, base_dir=tmp_path,
        client_factory=_client_factory(called), planner="toc",
        exclusive_vram=False, release_gpu=False,
    )
    models = {c.model for c in cells}
    assert "big" not in models
    assert {"small-a", "small-b"} <= models
    assert "http://h:1" not in called
    assert "http://j:1" in called


def test_execute_plan_toc_tight_copack_runs_both_cells(tmp_path):
    (tmp_path / "p.txt").write_text("go", encoding="utf-8")
    paths = RunPaths(tmp_path / "run-toc-pack")
    footprints = {"small-a": 3_000_000_000, "small-b": 4_000_000_000}
    cells = execute_plan(
        _two_box_cfg(busy_a=True), _batteries(), paths, base_dir=tmp_path,
        client_factory=_client_factory(), planner="toc", footprints=footprints,
        exclusive_vram=False, release_gpu=False,
    )
    assert {c.model for c in cells} == {"small-a", "small-b"}
    assert all(c.quality == 1.0 for c in cells)


def test_execute_plan_default_planner_is_sequencer(tmp_path, monkeypatch):
    (tmp_path / "p.txt").write_text("go", encoding="utf-8")
    seen: dict = {}
    real_plan_run = __import__("llm_bench_local.sequencer", fromlist=["plan_run"]).plan_run

    def spy_plan_run(*args, **kwargs):
        seen["sequencer"] = True
        return real_plan_run(*args, **kwargs)

    def boom_toc(*args, **kwargs):
        seen["toc"] = True
        raise AssertionError("toc planner must not run by default")

    monkeypatch.setattr("llm_bench_local.sequencer.plan_run", spy_plan_run)
    monkeypatch.setattr("llm_bench_local.runner.plan_run", spy_plan_run)
    try:
        monkeypatch.setattr("llm_bench_local.toc_adapter.plan_toc_run", boom_toc)
    except AttributeError:
        pass
    paths = RunPaths(tmp_path / "run-default")
    cells = execute_plan(
        _two_box_cfg(busy_a=True), _batteries(), paths, base_dir=tmp_path,
        client_factory=_client_factory(),
    )
    assert seen.get("sequencer") is True
    assert "toc" not in seen
    assert {c.model for c in cells} == {"small-a", "small-b"}


def test_execute_plan_unknown_planner_raises(tmp_path):
    (tmp_path / "p.txt").write_text("go", encoding="utf-8")
    paths = RunPaths(tmp_path / "run-bad")
    with pytest.raises(ValueError, match="planner"):
        execute_plan(
            _two_box_cfg(), _batteries(), paths, base_dir=tmp_path,
            client_factory=_client_factory(), planner="nope",
        )
