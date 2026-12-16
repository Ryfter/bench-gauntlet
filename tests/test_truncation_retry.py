"""A reply the token budget cut off gets one more try with twice the room."""
from __future__ import annotations

import json

import pytest

from llm_bench_local import errors
from llm_bench_local.battery import Battery, Case
from llm_bench_local.client import ChatResult
from llm_bench_local.models import CaseRecord, CaseResult
from llm_bench_local.runner import (
    RunPaths,
    append_case_record,
    read_case_records,
    run_cell,
)

BUDGET = 100


class ScriptedClient:
    def __init__(self, *replies: ChatResult | BaseException) -> None:
        self.replies = list(replies)
        self.budgets: list[int] = []

    def chat(self, model: str, prompt: str, max_tokens: int = 512,
             temperature: float = 0.0) -> ChatResult:
        self.budgets.append(max_tokens)
        outcome = self.replies.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def _cut(text: str = "thinking and thinking") -> ChatResult:
    return ChatResult(text=text, finish_reason="length", latency_s=2.0,
                      prompt_tokens=10, completion_tokens=BUDGET)


def _done(text: str = "x") -> ChatResult:
    return ChatResult(text=text, finish_reason="stop", latency_s=3.0,
                      prompt_tokens=10, completion_tokens=40)


def _run(client, tmp_path, sink=None):
    (tmp_path / "p.txt").write_text("q", encoding="utf-8")
    battery = Battery(capability="classify", max_tokens=BUDGET, cases=[
        Case(id="c1", scoring="exact", expect="x", prompt_file="p.txt")])
    return run_cell(client, model="m", target="t", box="b", context=4096,
                    battery=battery, base_dir=tmp_path, case_sink=sink)


def test_cut_off_failure_is_retried_with_double_budget(tmp_path):
    client = ScriptedClient(_cut(), _done())
    _run(client, tmp_path)
    assert client.budgets == [BUDGET, 2 * BUDGET]


def test_retry_that_finishes_is_scored_normally(tmp_path):
    got: list[CaseRecord] = []
    cell = _run(ScriptedClient(_cut(), _done("x")), tmp_path, got.append)
    assert cell.quality == 1.0 and cell.scored_coverage == 1.0
    rec = got[0]
    assert rec.retried and rec.result.passed and rec.reply == "x" and not rec.truncated


def test_retry_that_is_cut_off_again_stays_unscored_and_counted(tmp_path):
    client = ScriptedClient(_cut(), _cut())
    got: list[CaseRecord] = []
    cell = _run(client, tmp_path, got.append)
    assert len(client.budgets) == 2
    assert got[0].result.failure_mode == "truncated" and got[0].result.score is None
    assert cell.cases == 1 and cell.scored_coverage == 0.0 and cell.quality is None


def test_a_cut_off_reply_that_already_passes_is_not_retried(tmp_path):
    client = ScriptedClient(ChatResult(text="x", finish_reason="length"))
    cell = _run(client, tmp_path)
    assert len(client.budgets) == 1 and cell.quality == 1.0


def test_a_failure_the_cut_does_not_explain_is_not_retried(tmp_path, monkeypatch):
    wrong = CaseResult(case_id="c1", method="code-exec", score=0.0, passed=False,
                       failure_mode="wrong_answer")
    monkeypatch.setattr("llm_bench_local.runner.score_case",
                        lambda *a, **k: wrong.model_copy())
    client = ScriptedClient(_cut())
    _run(client, tmp_path)
    assert len(client.budgets) == 1


def test_a_reply_that_was_not_cut_off_is_not_retried(tmp_path):
    client = ScriptedClient(_done("no"))
    cell = _run(client, tmp_path)
    assert len(client.budgets) == 1 and cell.quality == 0.0


def test_retry_cost_counts_in_the_cell_and_the_record(tmp_path):
    got: list[CaseRecord] = []
    cell = _run(ScriptedClient(_cut(), _done()), tmp_path, got.append)
    assert got[0].latency_s == 5.0
    assert got[0].prompt_tokens == 20 and got[0].completion_tokens == BUDGET + 40
    assert cell.completion_tokens == BUDGET + 40


def test_a_retry_that_cannot_reach_the_model_keeps_the_first_outcome(tmp_path):
    got: list[CaseRecord] = []
    cell = _run(ScriptedClient(_cut(), errors.LLMBenchError("gone")), tmp_path, got.append)
    assert got[0].result.failure_mode == "truncated" and got[0].finished
    assert cell.scored_coverage == 0.0


def test_retry_is_recorded_in_the_case_row(tmp_path):
    paths = RunPaths(tmp_path / "run")
    paths.ensure()

    def sink(record: CaseRecord) -> None:
        append_case_record(paths, model="m", target="t", context=4096,
                           capability="classify", record=record)

    _run(ScriptedClient(_cut(), _done("x")), tmp_path, sink)
    row = json.loads(paths.cases.read_text(encoding="utf-8").splitlines()[0])
    assert row["retried"] is True and row["reply"] == "x"
    saved = read_case_records(paths, model="m", target="t", context=4096,
                              capability="classify")["c1"]
    assert saved.retried


@pytest.mark.parametrize("field", ["retried"])
def test_a_plain_record_is_not_marked_retried(field):
    assert getattr(CaseRecord(result=CaseResult(
        case_id="c", method="exact", score=1.0, passed=True)), field) is False
