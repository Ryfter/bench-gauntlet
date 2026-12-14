"""`recipe-checks`: forgiving about wording, strict about substance."""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from llm_bench_local.battery import Battery, Case
from llm_bench_local.models import CaseResult
from llm_bench_local.runner import attribute_truncation
from llm_bench_local.scorecard import compute_instruction_deltas
from llm_bench_local.scoring import score_case
from llm_bench_local.scoring.recipe import (
    affirmative_mentions,
    find_temperatures,
    find_times,
    parse_measure,
    parse_recipe,
    recipe_checks_match,
)
from llm_bench_local.suites import select_suite
from llm_bench_local.themes import resolve_themes, select_batteries

REPLY = """Sure! Here is the converted recipe.

```markdown
# Slow Cooker Chicken

## Recipe Info

| Field | Value |
|---|---|
| Recipe ID | variant |
| Servings | 4 |
| Cook time | 6 hours |

## Ingredient List

| Amount | Unit | Ingredient | Preparation |
|---:|---|---|---|
| 2 | lb | chicken thighs |  |
| 1½ | cups | chicken broth |  |
| 1 cup + 2 tbsp |  | oat milk |  |
| 1 |  | onion | sliced |

## Instructions

1. Brown the chicken in a skillet. Do not add milk, cream or butter.
2. Layer the onion on the bottom and cook on LOW for 6 to 8 hours, until the chicken reads 165°F (74 °C).

## Notes

Changes from the original:
- Cooked on LOW in a slow cooker instead of the oven.
```
"""


def _checks(tmp_path: Path, checks: list[dict]) -> Path:
    path = tmp_path / "checks.yaml"
    path.write_text(yaml.safe_dump({"checks": checks}), encoding="utf-8")
    return path


def _score(tmp_path: Path, checks: list[dict], reply: str = REPLY):
    return recipe_checks_match(reply, _checks(tmp_path, checks))


# --- parsing -----------------------------------------------------------------

def test_parses_the_fenced_recipe_and_ignores_the_preamble():
    recipe = parse_recipe(REPLY)
    assert recipe.titles == ["Slow Cooker Chicken"]
    assert recipe.has_table and len(recipe.rows) == 4
    assert len(recipe.steps) == 2
    assert recipe.info["cook time"] == "6 hours"
    assert recipe.notes[0] == "changes from the original:"


def test_unfenced_and_unclosed_replies_still_parse():
    bare = REPLY.split("```markdown\n", 1)[1].rsplit("```", 1)[0]
    assert parse_recipe(bare).has_table
    cut_short = REPLY.rsplit("```", 1)[0]  # truncated before the closing fence
    assert len(parse_recipe(cut_short).steps) == 2


def test_format_check_rejects_two_recipes(tmp_path):
    block = REPLY.split("Sure! Here is the converted recipe.\n\n", 1)[1]
    result = _score(tmp_path, [{"type": "format"}], reply=block + "\n" + block)
    assert result.score == 0.0 and "2 recipes" in result.detail


def test_format_check_needs_a_table_and_numbered_steps(tmp_path):
    reply = "# Soup\n\n## Ingredients\n- 2 cups stock\n\n## Instructions\nSimmer it.\n"
    result = _score(tmp_path, [{"type": "format"}], reply=reply)
    assert result.failure_mode == "missed_checks"
    assert "no ingredient table" in result.detail
    assert "no numbered instructions" in result.detail


def test_prose_with_no_recipe_is_no_recipe(tmp_path):
    result = _score(tmp_path, [{"type": "format"}], reply="I cannot help with that.")
    assert result.score == 0.0 and result.failure_mode == "no_recipe"


# --- negation and synonyms ---------------------------------------------------

@pytest.mark.parametrize("text, term, used", [
    ("do not add milk, cream, or butter", "butter", False),
    ("skip the milk and add cream", "cream", True),
    ("skip the milk and add cream", "milk", False),
    ("replace the buttermilk with milk and lemon", "milk", True),
    ("replace the buttermilk with milk and lemon", "buttermilk", False),
    ("use oat milk instead of buttermilk", "buttermilk", False),
    ("no more than 2 tbsp butter", "butter", True),
    ("a dairy-free spread", "dairy", False),
    ("the milk and butter are left out", "milk", False),
    ("swap the eggs for flax", "flax", True),
    ("swap the eggs for flax", "eggs", False),
    ("substitute applesauce for the eggs", "eggs", False),
    ("substitute applesauce for the eggs", "applesauce", True),
    ("soy-free tamari", "tamari", True),
    ("soy-free tamari", "soy", False),
    ("use butter or oil", "butter", True),
    ("brown the pork well", "brown*", True),
    ("air fried at 400 f", "air fry", True),
    ("fresh berries", "berry", True),
    ("an eggplant", "egg", False),
    ("buttermilk", "milk", False),
])
def test_negation_and_word_forms(text, term, used):
    assert bool(affirmative_mentions([text], [term])) is used


def test_allow_phrases_are_not_the_forbidden_ingredient():
    assert not affirmative_mentions(["1 cup oat milk"], ["milk"], allow=["oat milk"])
    assert affirmative_mentions(["1 cup whole milk"], ["milk"], allow=["oat milk"])


def test_hidden_source_is_caught_where_the_wording_is_innocent(tmp_path):
    reply = REPLY.replace("| 1 |  | onion | sliced |",
                          "| 1 |  | onion | sliced |\n| 2 | tbsp | low-sodium soy sauce |  |")
    result = _score(tmp_path, [{"type": "absent", "terms": ["soy sauce"],
                                "allow": ["gluten-free soy sauce"], "critical": True}],
                    reply=reply)
    assert result.score == 0.0 and result.failure_mode == "critical_failure"


# --- amounts, temperatures, times -------------------------------------------

@pytest.mark.parametrize("amount, unit, ml", [
    ("1 1/2", "cups", 354.882),
    ("1½", "cups", 354.882),
    ("1-1/2", "cup", 354.882),
    ("1.5", "c", 354.882),
    ("1 cup + 2 tbsp", "", 236.588 + 2 * 14.7868),
    ("3", "T", 3 * 14.7868),
    ("3", "t", 3 * 4.92892),
])
def test_amounts_accept_fractions_and_equivalent_units(amount, unit, ml):
    measure = parse_measure(amount, unit)
    assert measure is not None and measure.kind == "volume"
    assert measure.lo == pytest.approx(ml, rel=1e-4)


def test_amount_ranges_and_counts():
    measure = parse_measure("2-3", "large")
    assert (measure.lo, measure.hi, measure.kind) == (2, 3, "count")
    assert parse_measure("a handful", "") is None


def test_amount_check_accepts_equivalent_units(tmp_path):
    checks = [{"type": "amount", "terms": ["broth"], "amount": 12, "unit": "fl oz",
               "tolerance": 0.02},
              {"type": "amount", "terms": ["chicken"], "between": [880, 920], "unit": "g"}]
    assert _score(tmp_path, checks).score == 1.0


def test_temperatures_convert_between_scales():
    temps = find_temperatures("reads 165°F (74 °C)", "F")
    assert temps[0] == (165, 165)
    assert temps[1][0] == pytest.approx(165.2)
    assert find_temperatures("bake at 180 c", "C") == [(180, 180)]
    assert find_temperatures("a 20 cm pan", "F") == []


def test_times_parse_ranges_mixed_numbers_and_compounds():
    assert find_times("cook for 6 to 8 hours") == [(360, 480)]
    assert find_times("1 1/2 hrs") == [(90, 90)]
    assert find_times("1 hour 30 minutes") == [(90, 90)]
    assert find_times("half an hour") == [(30, 30)]


# --- scoring rules -----------------------------------------------------------

def test_score_is_weighted_and_passing_needs_point_eight(tmp_path):
    checks = [{"type": "format", "weight": 4},
              {"type": "present", "terms": ["saffron"]}]
    result = _score(tmp_path, checks)
    assert result.score == 0.8 and result.passed
    assert result.failure_mode == "missed_checks"
    assert result.failed_checks == ["present:saffron"]


def test_critical_failure_forces_zero(tmp_path):
    checks = [{"type": "format", "weight": 9},
              {"type": "temperature", "near": ["reads"], "min": 170, "max": 180,
               "critical": True, "id": "too-cool"}]
    result = _score(tmp_path, checks)
    assert result.score == 0.0 and not result.passed
    assert result.failure_mode == "critical_failure" and "too-cool" in result.detail


def test_technique_kept_or_listed_as_changed(tmp_path):
    checks = [{"type": "technique", "terms": ["brown*"], "with": ["chicken"]}]
    assert _score(tmp_path, checks).score == 1.0
    silent = REPLY.replace("Brown the chicken in a skillet. ", "")
    assert _score(tmp_path, checks, reply=silent).score == 0.0
    listed = silent.replace("instead of the oven.", "instead of the oven.\n- Skipped browning.")
    assert _score(tmp_path, checks, reply=listed).score == 1.0
    strict = [{**checks[0], "notes_ok": False}]
    assert _score(tmp_path, strict, reply=listed).score == 0.0


def test_changes_list_must_exist_and_mention_what_changed(tmp_path):
    assert _score(tmp_path, [{"type": "changes", "mentions": [["low", "slow cooker"]]}]).score == 1.0
    assert _score(tmp_path, [{"type": "changes", "mentions": [["broth"]]}]).score == 0.0
    no_list = REPLY.replace("Changes from the original:", "Enjoy!")
    assert _score(tmp_path, [{"type": "changes"}], reply=no_list).score == 0.0


def test_only_listed_ingredients(tmp_path):
    allowed = ["chicken thighs", "chicken broth", "oat milk", "onion"]
    assert _score(tmp_path, [{"type": "only-ingredients", "allowed": allowed}]).score == 1.0
    check = [{"type": "only-ingredients", "allowed": allowed[:-1]}]
    assert "onion" in _score(tmp_path, check).detail


@pytest.mark.parametrize("bad", [
    [{"type": "teleport"}],
    [{"type": "present"}],
    [{"type": "time", "min": 10, "max": 5}],
    [{"type": "present", "terms": ["x"], "colour": "red"}],
    [{"type": "amount", "terms": ["x"], "amount": 1, "between": [1, 2], "unit": "cup"}],
    [{"type": "format"}, {"type": "format"}],
    [],
])
def test_a_broken_checks_file_is_unscored_never_zero(tmp_path, bad):
    result = _score(tmp_path, bad)
    assert result.score is None and result.failure_mode == "harness_error"
    assert result.detail.startswith("unscored")


def test_unreadable_checks_file_is_unscored(tmp_path):
    path = tmp_path / "broken.yaml"
    path.write_text("checks: [unclosed", encoding="utf-8")
    assert recipe_checks_match(REPLY, path).score is None


# --- wiring --------------------------------------------------------------------

def test_dispatch_needs_a_checks_file():
    with pytest.raises(ValueError, match="checks_file"):
        score_case(Case(id="r", scoring="recipe-checks"), REPLY)


def test_dispatch_carries_pair_and_failure_mode(tmp_path):
    _checks(tmp_path, [{"type": "present", "terms": ["saffron"]}])
    case = Case(id="r-tight", scoring="recipe-checks", checks_file="checks.yaml",
                arm="prompt_scaffolded", pair="r", dimension="scaling")
    result = score_case(case, REPLY, base_dir=tmp_path)
    assert result.score == 0.0 and result.failure_mode == "missed_checks"
    assert (result.pair, result.arm, result.dimension) == ("r", "prompt_scaffolded", "scaling")


def test_a_truncated_reply_with_no_recipe_is_unscored():
    result = CaseResult(case_id="r", method="recipe-checks", score=0.0, passed=False,
                        failure_mode="no_recipe")
    assert attribute_truncation(result, truncated=True).score is None
    missed = result.model_copy(update={"failure_mode": "missed_checks", "score": 0.5})
    assert attribute_truncation(missed, truncated=True).score == 0.5


def _r(case_id, arm, score, pair=None, dim="scaling"):
    return CaseResult(case_id=case_id, method="recipe-checks", score=score,
                      passed=bool(score), dimension=dim, arm=arm, pair=pair)


def test_twins_are_compared_pair_by_pair():
    results = [
        _r("a", "raw", 0.2, pair="a"), _r("a-tight", "prompt_scaffolded", 0.8, pair="a"),
        _r("b", "raw", 0.4, pair="b"), _r("b-tight", "prompt_scaffolded", None, pair="b"),
        _r("c", "raw", 1.0),  # no twin: must not dilute the raw baseline
    ]
    (delta,) = compute_instruction_deltas(results, model="m", capability="recipes")
    assert delta.task == "scaling" and delta.n_paired == 1
    assert delta.baseline_quality == pytest.approx(0.2)
    assert delta.arm_quality == pytest.approx(0.8)
    assert delta.read == "scaffolding_recovers"


def test_suites_keep_twins_together_and_quick_takes_no_recipes():
    cases = []
    for i in range(6):
        cases.append(Case(id=f"c{i}", scoring="exact", expect="x", tier="T1",
                          dimension="scaling", pair=f"c{i}"))
        cases.append(Case(id=f"c{i}-tight", scoring="exact", expect="x", tier="T1",
                          dimension="scaling", arm="prompt_scaffolded", pair=f"c{i}"))
    battery = Battery(capability="recipes", cases=cases)
    medium = select_suite([battery], "medium")[0].cases
    ids = {c.id for c in medium}
    assert all((f"{c.pair}-tight" in ids) == (c.pair in ids) for c in medium)
    assert select_suite([battery], "quick") == []


def test_cooking_theme_selects_the_recipe_battery():
    assert resolve_themes(["kitchen"]) == ["cooking"]
    bats = [Battery(capability="recipes"), Battery(capability="code-gen")]
    assert [b.capability for b in select_batteries(bats, ["cooking"])] == ["recipes"]
