"""The recipe battery proves itself, the way code-gen cases do.

For every deterministic case:
    reference reply -> scores exactly 1.0  (the checks can be satisfied)
    wrong reply     -> scores below 1.0    (the checks catch a real defect)

and no check reaches the prompt. The generated files must match their
sources (`scripts/gen_recipes.py`), so nobody hand-edits a checks file the
reference was never run against.
"""
from __future__ import annotations

import importlib.util
import re
from collections import Counter
from pathlib import Path

import pytest
import yaml

from llm_bench_local.battery import load_battery
from llm_bench_local.integrity import find_prompt_leak
from llm_bench_local.scoring import score_case
from llm_bench_local.scoring.recipe import load_checks, recipe_checks_match

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "cases" / "recipes"
REF = CASES / "reference"

_spec = importlib.util.spec_from_file_location("gen_recipes", ROOT / "scripts" / "gen_recipes.py")
assert _spec and _spec.loader
gen = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gen)

EXPECTED_JOBS = {"method-conversion": 14, "scaling": 8, "substitution": 8,
                 "cupboard": 5, "altitude": 5, "dietary": 5, "fusion": 5}


def _battery():
    return load_battery(ROOT / "batteries" / "recipes.yaml")


def _specs() -> list[dict]:
    return gen.load_specs(ROOT)


def _deterministic_ids() -> list[str]:
    return [s["id"] for s in _specs() if s["dimension"] != "fusion"]


def test_generated_files_match_their_sources():
    stale = [str(rel) for rel, text in gen.render_all(ROOT).items()
             if not (ROOT / rel).exists()
             or (ROOT / rel).read_text(encoding="utf-8") != text]
    assert not stale, f"run `python scripts/gen_recipes.py`; stale: {stale[:5]}"


def test_fifty_distinct_recipes_split_across_the_jobs():
    specs = _specs()
    assert Counter(s["dimension"] for s in specs) == EXPECTED_JOBS
    titles = [s["original"]["title"].lower() for s in specs]
    assert len(set(titles)) == 50, "every case needs its own invented recipe"
    assert all(s["tier"] in {"T1", "T2", "T3", "T4"} for s in specs)


def test_battery_cases_carry_tier_dimension_and_scoring():
    battery = _battery()
    assert battery.capability == "recipes"
    for case in battery.cases:
        assert case.dimension in EXPECTED_JOBS
        if case.dimension == "fusion":
            assert case.scoring == "judge" and case.rubric
        else:
            assert case.scoring == "recipe-checks" and case.checks_file
            assert (ROOT / case.checks_file).exists()
        assert (ROOT / str(case.prompt_file)).exists()


def test_twenty_tight_pairs_spread_across_the_jobs():
    cases = _battery().cases
    tight = [c for c in cases if c.arm == "prompt_scaffolded"]
    assert len(tight) == 20
    by_id = {c.id: c for c in cases}
    for twin in tight:
        raw = by_id[twin.pair]
        assert raw.arm == "raw" and raw.pair == raw.id
        assert raw.checks_file == twin.checks_file, "both arms must use identical checks"
        assert raw.dimension == twin.dimension and raw.tier == twin.tier
    jobs = Counter(c.dimension for c in tight)
    assert "fusion" not in jobs
    assert set(jobs) == set(EXPECTED_JOBS) - {"fusion"}
    # Weighted to the trickier cases.
    assert sum(c.tier in {"T3", "T4"} for c in tight) >= 10


def test_tight_prompt_uses_the_template_the_job_facts_and_the_same_recipe():
    template = (CASES / "tight-prompt-template.txt").read_text(encoding="utf-8")
    head = template.split("{JOB}")[0]
    for spec in _specs():
        if not spec.get("tight"):
            continue
        tight = (CASES / f"{spec['id']}.tight.txt").read_text(encoding="utf-8")
        raw = (CASES / f"{spec['id']}.txt").read_text(encoding="utf-8")
        assert tight.startswith(head)
        assert "{JOB}" not in tight and "{RECIPE}" not in tight
        recipe = gen.render_recipe(spec["original"], "original")
        assert recipe in tight and recipe in raw
        facts = {"cupboard": spec["job"].get("pantry", []),
                 "scaling": [str(spec["job"].get("to", ""))],
                 "altitude": [f"{spec['job'].get('feet', 0):,}"],
                 "substitution": [spec["job"].get("missing", "")],
                 "dietary": [spec["job"].get("goal", "")]}.get(spec["dimension"], [])
        for fact in facts:
            assert fact in tight, f"{spec['id']}: job fact {fact!r} missing from tight prompt"


def test_every_prompt_has_the_app_shape():
    for spec in _specs():
        prompt = (CASES / f"{spec['id']}.txt").read_text(encoding="utf-8")
        assert "starting with `Changes from the original:`" in prompt
        assert "Reply format:" in prompt and "```markdown" in prompt
        # Job, guidance, changes line, reply format, then the recipe last.
        assert prompt.index("Changes from the original:") < prompt.index("Reply format:") \
            < prompt.index("Original recipe:")
        assert prompt.rstrip().endswith(spec["original"]["steps"][-1])


@pytest.mark.parametrize("case_id", _deterministic_ids())
def test_checks_file_is_valid(case_id: str):
    assert load_checks(CASES / "checks" / f"{case_id}.yaml")


@pytest.mark.parametrize("case_id", _deterministic_ids())
def test_reference_reply_scores_one(case_id: str):
    reply = (REF / f"{case_id}.ref.md").read_text(encoding="utf-8")
    result = recipe_checks_match(reply, CASES / "checks" / f"{case_id}.yaml")
    assert result.score == 1.0, f"{case_id}: reference scored {result.score}: {result.detail}"
    assert result.passed and result.failure_mode == "none"


@pytest.mark.parametrize("case_id", _deterministic_ids())
def test_wrong_reply_is_caught(case_id: str):
    reply = (REF / f"{case_id}.wrong.md").read_text(encoding="utf-8")
    result = recipe_checks_match(reply, CASES / "checks" / f"{case_id}.yaml")
    assert result.score is not None, f"{case_id}: wrong reply unscored: {result.detail}"
    assert result.score < 1.0, f"{case_id}: the wrong reply still scored 1.0"
    assert result.failed_checks, f"{case_id}: failure names no check"


@pytest.mark.parametrize("case_id", _deterministic_ids())
def test_checks_do_not_leak_into_the_prompts(case_id: str):
    checks_text = (CASES / "checks" / f"{case_id}.yaml").read_text(encoding="utf-8")
    data = yaml.safe_load(checks_text)
    prompts = [(CASES / f"{case_id}.txt").read_text(encoding="utf-8")]
    tight = CASES / f"{case_id}.tight.txt"
    if tight.exists():
        prompts.append(tight.read_text(encoding="utf-8"))
    for prompt in prompts:
        assert find_prompt_leak(prompt, checks_text) is None
        lowered = prompt.lower()
        for check in data["checks"]:
            why = str(check.get("why", ""))
            if why:
                assert why.lower() not in lowered, (
                    f"{case_id}: the reason for check {check.get('id')!r} is in the prompt")
        # The reference rewrite is the answer key: none of its changed lines
        # may appear in a prompt.
        reference = (REF / f"{case_id}.ref.md").read_text(encoding="utf-8")
        notes = reference.split("Changes from the original:", 1)[1]
        for line in notes.splitlines():
            line = line.strip("- ").strip()
            if len(line) > 25:
                assert line not in prompt, f"{case_id}: reference note leaks: {line[:50]!r}"


def test_judge_cases_need_a_judge_and_name_the_dish():
    for case in _battery().cases:
        if case.dimension != "fusion":
            continue
        assert "Changes from the original" in (case.rubric or "")
        assert re.search(r"recognisably", case.rubric or "")


def test_dispatch_scores_reference_through_score_case():
    battery = _battery()
    case = next(c for c in battery.cases if c.scoring == "recipe-checks" and c.pair)
    reply = (REF / f"{case.pair}.ref.md").read_text(encoding="utf-8")
    result = score_case(case, reply, base_dir=ROOT)
    assert result.score == 1.0 and result.method == "recipe-checks"
    assert result.pair == case.pair and result.dimension == case.dimension


def _mock_client(reply_text: str):
    import httpx

    from llm_bench_local.client import OpenAIClient
    from tests.helpers import sse

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=sse(reply_text, completion_tokens=7))
    return OpenAIClient(base_url="http://w:1", transport=httpx.MockTransport(handler))


def test_runner_refuses_a_prompt_that_carries_its_checks(tmp_path):
    from llm_bench_local import integrity
    from llm_bench_local.battery import Battery, Case
    from llm_bench_local.runner import run_cell

    why = "why: the reference answer is one and three quarter cups of flour"
    (tmp_path / "p.txt").write_text(f"Scale this. Note {why}", encoding="utf-8")
    (tmp_path / "c.yaml").write_text(f"checks:\n- type: format\n  {why}\n", encoding="utf-8")
    battery = Battery(capability="recipes", cases=[Case(
        id="leaky", scoring="recipe-checks", prompt_file="p.txt", checks_file="c.yaml")])
    with pytest.raises(integrity.IntegrityError, match="hidden test content"):
        run_cell(_mock_client("x"), model="m", target="t", box="b", context=4096,
                 battery=battery, base_dir=tmp_path)


def test_a_paired_case_runs_end_to_end_and_reports_the_arm_delta():
    from llm_bench_local.runner import run_cell

    battery = _battery()
    pair_id = "sc-oat-pancakes-4-to-10"
    twins = battery.model_copy(update={"cases": [c for c in battery.cases if c.pair == pair_id]})
    assert len(twins.cases) == 2
    reply = (REF / f"{pair_id}.ref.md").read_text(encoding="utf-8")
    cell = run_cell(_mock_client(reply), model="m", target="t", box="b", context=8192,
                    battery=twins, base_dir=ROOT)
    assert cell.quality == 1.0 and cell.cases == 2
    assert cell.quality_by_arm == {"prompt_scaffolded": 1.0, "raw": 1.0}
    (delta,) = cell.instruction_deltas
    assert delta.task == "scaling" and delta.n_paired == 1 and delta.delta == 0.0
