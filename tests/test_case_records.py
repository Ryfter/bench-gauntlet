"""Every finished case is saved at once; a stopped run resumes at the next case."""
from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from llm_bench_local import errors, vram
from llm_bench_local.battery import Battery, Case
from llm_bench_local.client import ChatResult, OpenAIClient
from llm_bench_local.config import Box, LLMBenchConfig, ModelProfile, Target
from llm_bench_local.models import CaseRecord, CaseResult, RunMeta
from llm_bench_local.report_html import render_html
from llm_bench_local.runner import (
    RunPaths,
    append_case_record,
    assemble_scorecard,
    execute_plan,
    read_case_records,
    run_cell,
)
from llm_bench_local.scorecard import render_markdown, write_json
from tests.helpers import sse

PROFILE: dict[str, Any] = dict(model="m", target="t", context=4096, capability="classify")


class FakeClient:
    """Answers each prompt from a script; records what it was asked."""

    def __init__(self, script: dict[str, object]) -> None:
        self.script = script
        self.asked: list[str] = []
        self.seen: list[str] = []   # events, to check ordering against the sink

    def chat(self, model: str, prompt: str, max_tokens: int = 512,
             temperature: float = 0.0) -> ChatResult:
        self.asked.append(prompt)
        self.seen.append(f"ask:{prompt}")
        outcome = self.script[prompt]
        if isinstance(outcome, BaseException):
            raise outcome
        assert isinstance(outcome, ChatResult)
        return outcome


def _reply(text: str, **kw) -> ChatResult:
    kw.setdefault("prompt_tokens", 11)
    kw.setdefault("completion_tokens", 3)
    kw.setdefault("latency_s", 0.5)
    kw.setdefault("ttft_s", 0.1)
    return ChatResult(text=text, **kw)


def _battery(tmp_path, n: int = 3) -> Battery:
    cases = []
    for i in range(1, n + 1):
        (tmp_path / f"p{i}.txt").write_text(f"q{i}", encoding="utf-8")
        cases.append(Case(id=f"c{i}", scoring="exact", expect="x", prompt_file=f"p{i}.txt"))
    return Battery(capability="classify", cases=cases)


def _run(client, battery, tmp_path, sink=None, resumed=None):
    return run_cell(client, model="m", target="t", box="b", context=4096,
                    battery=battery, base_dir=tmp_path, case_sink=sink, resumed=resumed)


def _rows(paths: RunPaths) -> list[dict]:
    return [json.loads(line) for line in paths.cases.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def test_every_case_is_sunk_as_it_finishes(tmp_path):
    battery = _battery(tmp_path)
    client = FakeClient({f"q{i}": _reply("x") for i in (1, 2, 3)})

    def sink(record: CaseRecord) -> None:
        client.seen.append(f"sink:{record.result.case_id}")

    _run(client, battery, tmp_path, sink)
    assert client.seen == ["ask:q1", "sink:c1", "ask:q2", "sink:c2", "ask:q3", "sink:c3"]


def test_record_carries_the_reply_and_timing(tmp_path):
    battery = _battery(tmp_path, 1)
    got: list[CaseRecord] = []
    _run(FakeClient({"q1": _reply("x", prompt_tokens=21, completion_tokens=8,
                                  latency_s=1.5, ttft_s=0.25)}), battery, tmp_path, got.append)
    rec = got[0]
    assert (rec.reply, rec.prompt_tokens, rec.completion_tokens) == ("x", 21, 8)
    assert (rec.latency_s, rec.ttft_s, rec.truncated, rec.finished) == (1.5, 0.25, False, True)
    assert rec.result.passed


def test_killed_run_keeps_finished_cases(tmp_path):
    paths = RunPaths(tmp_path / "run")
    paths.ensure()
    battery = _battery(tmp_path)
    client = FakeClient({"q1": _reply("x"), "q2": _reply("no"), "q3": KeyboardInterrupt()})

    def sink(record: CaseRecord) -> None:
        append_case_record(paths, record=record, **PROFILE)

    with pytest.raises(KeyboardInterrupt):
        _run(client, battery, tmp_path, sink)
    rows = _rows(paths)
    assert [r["case_id"] for r in rows] == ["c1", "c2"]
    assert [r["reply"] for r in rows] == ["x", "no"]


def _interrupted_then_resumed(tmp_path, error_on_3=None):
    paths = RunPaths(tmp_path / "run")
    paths.ensure()
    battery = _battery(tmp_path, 5)
    script: dict[str, object] = {f"q{i}": _reply("x" if i % 2 else "no") for i in range(1, 6)}
    first = dict(script, q3=error_on_3 or KeyboardInterrupt())

    def sink(record: CaseRecord) -> None:
        append_case_record(paths, record=record, **PROFILE)

    try:
        _run(FakeClient(first), battery, tmp_path, sink)
    except KeyboardInterrupt:
        pass
    second = FakeClient(script)
    done = read_case_records(paths, **PROFILE)
    cell = _run(second, battery, tmp_path, sink, resumed=done)
    return paths, battery, script, second, cell


def test_resume_skips_finished_cases_and_matches_an_uninterrupted_run(tmp_path):
    paths, battery, script, second, cell = _interrupted_then_resumed(tmp_path)
    assert second.asked == ["q3", "q4", "q5"]
    whole = _run(FakeClient(script), battery, tmp_path)
    for field in ("quality", "pass_rate", "scored_coverage", "cases", "errors",
                  "prompt_tokens", "completion_tokens", "latency_p50_s", "ttft_p50_s"):
        assert getattr(cell, field) == getattr(whole, field), field
    keys = [r["case_id"] for r in _rows(paths)]
    assert sorted(keys) == ["c1", "c2", "c3", "c4", "c5"]


def test_a_transport_error_case_is_run_again_on_resume(tmp_path):
    paths = RunPaths(tmp_path / "run")
    paths.ensure()
    battery = _battery(tmp_path, 3)

    def sink(record: CaseRecord) -> None:
        append_case_record(paths, record=record, **PROFILE)

    first = FakeClient({"q1": _reply("x"), "q2": errors.LLMBenchError("refused"),
                        "q3": _reply("x")})
    cell = _run(first, battery, tmp_path, sink)
    assert cell.errors == 1
    assert [r["finished"] for r in _rows(paths)] == [True, False, True]
    resumed = read_case_records(paths, **PROFILE)
    assert sorted(resumed) == ["c1", "c3"]
    second = FakeClient({"q2": _reply("x")})
    cell2 = _run(second, battery, tmp_path, sink, resumed=resumed)
    assert second.asked == ["q2"]
    assert cell2.errors == 0 and cell2.quality == 1.0 and cell2.cases == 3


def test_rows_from_older_runs_without_finished_are_ignored(tmp_path):
    paths = RunPaths(tmp_path / "run")
    paths.ensure()
    paths.cases.write_text(json.dumps({**PROFILE, "case_id": "c1", "score": 1.0,
                                       "passed": True}) + "\n", encoding="utf-8")
    assert read_case_records(paths, **PROFILE) == {}


def test_a_torn_last_line_is_skipped(tmp_path):
    paths = RunPaths(tmp_path / "run")
    paths.ensure()
    rec = CaseRecord(result=CaseResult(case_id="c1", method="exact", score=1.0, passed=True),
                     reply="x")
    append_case_record(paths, record=rec, **PROFILE)
    with open(paths.cases, "ab") as fh:
        fh.write(b'{"model": "m", "case_i')
    assert list(read_case_records(paths, **PROFILE)) == ["c1"]


def test_the_latest_row_for_a_case_wins(tmp_path):
    paths = RunPaths(tmp_path / "run")
    paths.ensure()
    for score, passed in ((0.0, False), (1.0, True)):
        append_case_record(paths, record=CaseRecord(
            result=CaseResult(case_id="c1", method="exact", score=score, passed=passed)),
            **PROFILE)
    assert read_case_records(paths, **PROFILE)["c1"].result.score == 1.0


def test_rows_for_other_profiles_are_not_mixed_in(tmp_path):
    paths = RunPaths(tmp_path / "run")
    paths.ensure()
    rec = CaseRecord(result=CaseResult(case_id="c1", method="exact", score=1.0, passed=True))
    append_case_record(paths, record=rec, **{**PROFILE, "model": "other"})
    assert read_case_records(paths, **PROFILE) == {}


def test_a_resumed_case_that_is_no_longer_in_the_battery_is_ignored(tmp_path):
    battery = _battery(tmp_path, 1)
    stale = CaseRecord(result=CaseResult(case_id="gone", method="exact", score=1.0,
                                         passed=True), reply="x")
    cell = _run(FakeClient({"q1": _reply("x")}), battery, tmp_path, resumed={"gone": stale})
    assert cell.cases == 1


# --- through execute_plan ---------------------------------------------------------

@pytest.fixture
def _no_real_vram(monkeypatch):
    monkeypatch.setattr(vram, "unload_all_local", lambda: [])
    monkeypatch.setattr(vram, "loaded_models", lambda: [])
    monkeypatch.setattr(vram, "load", lambda *a, **k: True)
    monkeypatch.setattr(vram, "unload", lambda *a, **k: True)
    monkeypatch.setattr(vram, "release_after_run", lambda *a, **k: [])


def _config() -> LLMBenchConfig:
    return LLMBenchConfig(
        targets=[Target(name="t", base_url="http://localhost:1", box="b")],
        boxes=[Box(id="b", hardware="RTX 2070 Super laptop", vram_gb=8, usage_class="broad")],
        models=[ModelProfile(target="t", id="m", context=4096)],
    )


def _factory(asked: list[str]):
    def make(base_url, api_key=None):
        def handler(request: httpx.Request) -> httpx.Response:
            if not request.content:   # the health check before a run
                return httpx.Response(200, json={"data": []})
            body = json.loads(request.content)
            asked.append(body["messages"][0]["content"])
            return httpx.Response(200, text=sse("x", completion_tokens=4))
        return OpenAIClient(base_url=base_url, transport=httpx.MockTransport(handler))
    return make


def test_execute_plan_resumes_a_half_finished_cell(tmp_path, _no_real_vram):
    paths = RunPaths(tmp_path / "run")
    paths.ensure()
    battery = _battery(tmp_path, 4)
    for cid in ("c1", "c2"):
        append_case_record(paths, record=CaseRecord(
            result=CaseResult(case_id=cid, method="exact", score=1.0, passed=True,
                              tier=None, dimension=None),
            reply="x", prompt_tokens=11, completion_tokens=3, latency_s=0.5), **PROFILE)
    asked: list[str] = []
    cells = execute_plan(_config(), [battery], paths, base_dir=tmp_path,
                         client_factory=_factory(asked), resume=True)
    assert asked == ["q3", "q4"]
    assert cells[0].cases == 4 and cells[0].quality == 1.0
    assert len({r["case_id"] for r in _rows(paths)}) == 4


def test_replies_stay_out_of_every_exported_file(tmp_path, _no_real_vram):
    paths = RunPaths(tmp_path / "run")
    battery = _battery(tmp_path, 1)

    def factory(base_url, api_key=None):
        return OpenAIClient(base_url=base_url, transport=httpx.MockTransport(
            lambda request: httpx.Response(200, text=sse("SECRET-REPLY-TEXT"))))

    execute_plan(_config(), [battery], paths, base_dir=tmp_path, client_factory=factory)
    assert "SECRET-REPLY-TEXT" in paths.cases.read_text(encoding="utf-8")
    sc = assemble_scorecard(RunMeta(id="r", date="2026-12-15", gauntlet_version="0"), paths)
    out = tmp_path / "out"
    out.mkdir()
    write_json(sc, out / "private.json")
    write_json(sc, out / "shared.json", share=True)
    exported = [(out / "private.json").read_text(encoding="utf-8"),
                (out / "shared.json").read_text(encoding="utf-8"),
                render_markdown(sc), render_markdown(sc, share=True),
                render_html(sc), render_html(sc, share=True)]
    assert all("SECRET-REPLY-TEXT" not in text for text in exported)
