"""Run sizes: quick, medium, full. Smaller suites are subsets of larger ones."""
from __future__ import annotations

from collections import Counter

import pytest

from llm_bench_local.battery import Battery, Case, load_batteries
from llm_bench_local.suites import SUITE_IDS, resolve_suite, select_suite


def _seeded() -> list[Battery]:
    return load_batteries("batteries")


def _ids(batteries: list[Battery]) -> set[tuple[str, str]]:
    return {(b.capability, c.id) for b in batteries for c in b.cases}


def _count(suite: str) -> int:
    return sum(len(b.cases) for b in select_suite(_seeded(), suite))


def test_full_is_every_seeded_case():
    assert _ids(select_suite(_seeded(), "full")) == _ids(_seeded())


def test_smaller_suites_are_nested_in_larger_ones():
    quick, medium, full = (_ids(select_suite(_seeded(), s)) for s in SUITE_IDS)
    assert quick < medium < full


def test_suite_sizes_stay_distinct():
    assert 20 <= _count("quick") <= 35
    assert 75 <= _count("medium") <= 110
    assert _count("full") >= 200


def test_quick_needs_no_judge_model():
    methods = {c.scoring for b in select_suite(_seeded(), "quick") for c in b.cases}
    assert "judge" not in methods
    assert all(b.capability != "judge" for b in select_suite(_seeded(), "quick"))


def test_medium_covers_every_capability():
    assert {b.capability for b in select_suite(_seeded(), "medium")} == {
        b.capability for b in _seeded()
    }


@pytest.mark.parametrize("suite", ["quick", "medium"])
def test_code_gen_sample_spreads_evenly_across_tiers(suite):
    code = next(b for b in select_suite(_seeded(), suite) if b.capability == "code-gen")
    tiers = Counter(c.tier for c in code.cases)
    assert set(tiers) == {"T1", "T2", "T3", "T4"}
    assert max(tiers.values()) - min(tiers.values()) <= 1


def test_prompt_lab_keeps_all_wrappers_of_a_task_together():
    lab = next(b for b in select_suite(_seeded(), "medium") if b.capability == "prompt-lab")
    arms = Counter(c.dimension for c in lab.cases)
    assert set(arms.values()) == {3}


def test_custom_battery_is_sampled_not_dropped():
    cases = [Case(id=f"c{i}", scoring="exact", expect="x") for i in range(9)]
    custom = [Battery(capability="mine", cases=cases)]
    assert [c.id for c in select_suite(custom, "quick")[0].cases] == ["c0", "c1"]
    assert len(select_suite(custom, "medium")[0].cases) == 5


def test_unknown_suite_names_the_choices():
    with pytest.raises(ValueError, match="quick, medium, full"):
        resolve_suite("huge")


def test_gauntlet_means_the_full_run():
    from llm_bench_local.suites import resolve_suite

    assert resolve_suite("gauntlet") == "full"
