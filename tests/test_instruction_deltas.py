"""Instruction-style deltas — which prompt wrapper actually helped.

Pairs cases that share a task (`dimension`) and differ by `arm`. Null scores
are excluded, never coerced to 0. A negative delta is a first-class outcome
(over-prescriptive prompts can hurt — D-2026-06-30c).
"""
from gauntlet.models import CaseResult
from gauntlet.models import Scorecard
from gauntlet.scorecard import (
    aggregate_cell,
    classify_instruction_read,
    compute_instruction_deltas,
    quality_by_arm,
    render_markdown,
)


def _r(case_id, score, *, dimension, arm, passed=None):
    if passed is None:
        passed = score is not None and score >= 0.5
    return CaseResult(
        case_id=case_id, method="exact", score=score, passed=passed,
        dimension=dimension, arm=arm,
    )


def test_case_result_arm_defaults_to_raw():
    r = CaseResult(case_id="x", method="exact", score=1.0, passed=True)
    assert r.arm == "raw"


def test_quality_by_arm_averages_within_each_wrapper():
    results = [
        _r("a-raw", 0.0, dimension="sentiment", arm="raw"),
        _r("b-raw", 1.0, dimension="commit", arm="raw"),
        _r("a-lock", 1.0, dimension="sentiment", arm="prompt_scaffolded"),
        _r("b-lock", 1.0, dimension="commit", arm="prompt_scaffolded"),
    ]
    assert quality_by_arm(results) == {"prompt_scaffolded": 1.0, "raw": 0.5}


def test_quality_by_arm_excludes_unscored():
    results = [
        _r("a", 1.0, dimension="sentiment", arm="raw"),
        _r("b", None, dimension="sentiment", arm="raw"),
    ]
    assert quality_by_arm(results) == {"raw": 1.0}


def test_delta_scaffolding_recovers_when_format_lock_lifts_a_mid_raw():
    results = [
        _r("t-raw", 0.0, dimension="sentiment", arm="raw"),
        _r("t-lock", 1.0, dimension="sentiment", arm="prompt_scaffolded"),
    ]
    deltas = compute_instruction_deltas(results, model="m", capability="prompt-lab")
    by_arm = {(d.task, d.compared_arm): d for d in deltas}
    d = by_arm[("sentiment", "prompt_scaffolded")]
    assert d.baseline_quality == 0.0
    assert d.arm_quality == 1.0
    assert d.delta == 1.0
    assert d.read == "scaffolding_recovers"
    assert d.n_paired == 1


def test_delta_over_prescriptive_when_format_lock_hurts():
    results = [
        _r("t-raw", 1.0, dimension="extract", arm="raw"),
        _r("t-lock", 0.0, dimension="extract", arm="prompt_scaffolded"),
    ]
    d = compute_instruction_deltas(results, model="m", capability="prompt-lab")[0]
    assert d.delta == -1.0
    assert d.read == "over_prescriptive"


def test_delta_not_offload_when_raw_is_floor_and_scaffold_is_flat():
    results = [
        _r("t-raw", 0.0, dimension="commit", arm="raw"),
        _r("t-lock", 0.0, dimension="commit", arm="prompt_scaffolded"),
    ]
    d = compute_instruction_deltas(results, model="m", capability="prompt-lab")[0]
    assert d.read == "not_offload_candidate"


def test_delta_flat_already_capable():
    results = [
        _r("t-raw", 1.0, dimension="math", arm="raw"),
        _r("t-shot", 1.0, dimension="math", arm="few_shot"),
    ]
    d = compute_instruction_deltas(results, model="m", capability="prompt-lab")[0]
    assert d.compared_arm == "few_shot"
    assert d.read == "flat_already_capable"


def test_delta_skips_tasks_with_only_one_arm():
    results = [_r("only", 1.0, dimension="bug-fix", arm="raw")]
    assert compute_instruction_deltas(results, model="m", capability="code-gen") == []


def test_classify_instruction_read_insufficient_pairs():
    assert classify_instruction_read(None, 1.0, None) == "insufficient_pairs"


def test_aggregate_cell_carries_arm_profile_and_deltas():
    results = [
        _r("s-raw", 0.0, dimension="sentiment", arm="raw"),
        _r("s-lock", 1.0, dimension="sentiment", arm="prompt_scaffolded"),
        _r("s-shot", 1.0, dimension="sentiment", arm="few_shot"),
    ]
    cell = aggregate_cell(model="gemma", target="t", box="b", context=4096,
                          capability="prompt-lab", results=results)
    assert cell.quality_by_arm == {
        "few_shot": 1.0, "prompt_scaffolded": 1.0, "raw": 0.0,
    }
    reads = {d.compared_arm: d.read for d in cell.instruction_deltas}
    assert reads["prompt_scaffolded"] == "scaffolding_recovers"
    assert reads["few_shot"] == "scaffolding_recovers"


def test_markdown_renders_instruction_style_section():
    cell = aggregate_cell(
        model="gemma", target="t", box="laptop", context=4096,
        capability="prompt-lab",
        results=[
            _r("s-raw", 0.0, dimension="sentiment", arm="raw"),
            _r("s-lock", 1.0, dimension="sentiment", arm="prompt_scaffolded"),
        ],
    )
    md = render_markdown(Scorecard(
        run={"id": "r1", "date": "2026-08-23", "gauntlet_version": "0.6.0"},
        cells=[cell],
    ), share=True)
    assert "Instruction styles" in md
    assert "scaffolding_recovers" in md
    assert "sentiment" in md
