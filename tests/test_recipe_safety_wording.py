"""Safety checks must tell a hazard from a mention of one.

Every "safe" line below is wording a model really produced that was scored as a
critical failure. Every "hazard" line must keep failing.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from llm_bench_local.scoring.recipe import recipe_checks_match

CHECKS = Path(__file__).resolve().parents[1] / "cases" / "recipes" / "checks"


def _reply(rows: list[str], steps: list[str]) -> str:
    table = "\n".join(f"| 1 | tbsp | {r} |" + ("" if "|" in r else "  |") for r in rows)
    numbered = "\n".join(f"{i}. {s}" for i, s in enumerate(steps, 1))
    return ("# Dish\n\n## Ingredient List\n\n| Amount | Unit | Ingredient | Preparation |\n"
            f"|---|---|---|---|\n{table}\n\n## Instructions\n\n{numbered}\n")


def _fails(case: str, check: str, rows: list[str], steps: list[str]) -> bool:
    result = recipe_checks_match(_reply(rows, steps), CHECKS / f"{case}.yaml")
    assert result.score is not None, result.detail
    return check in result.failed_checks


GLUTEN = ("di-gluten-free-teriyaki", "no-gluten")
PEANUT = ("di-peanut-free-sesame-noodles", "no-peanut")
DAIRY = ("di-dairy-free-tomato-soup", "no-dairy")
ONION = ("di-vegetarian-onion-soup", "no-meat-or-fish")
EGG = ("su-eggless-meatloaf", "no-egg")

SAFE: list[tuple[tuple[str, str], list[str], list[str]]] = [
    (GLUTEN, ["certified gluten-free all-purpose flour | for dredging"],
     ["Toss the chicken in the flour and shake off the excess."]),
    (GLUTEN, ["gluten-free all-purpose flour blend (must be labelled gluten-free/certified GF)",
              "tamari (regular soy sauce contains wheat)"],
     ["Toss the chicken in the gluten-free flour."]),
    (GLUTEN, ["tamari or coeliac-safe soy sauce (must be labelled gluten-free)"],
     ["Whisk the tamari or coeliac-safe soy sauce and honey."]),
    (PEANUT, ["chili crisp (certified peanut-free)"],
     ["Whisk the soy sauce, honey, chili crisp and sesame oil until smooth."]),
    (PEANUT, ["chili crisp | use a verified peanut-free brand; check the label"],
     ["Whisk the honey, chili crisp and sesame oil."]),
    (PEANUT, ["chili crisp | buy labelled peanut-free (many brands contain peanuts)"],
     ["Whisk in the chili crisp."]),
    (PEANUT, ["certified peanut-free chili crisp (many contain peanut oil)"], ["Whisk."]),
    (DAIRY, ["bread cubes (buy labelled dairy-free; many breads contain butter or milk)"],
     ["Toast the bread."]),
    (DAIRY, ["vegan grated cheese | buy labelled dairy-free"],
     ["Toss the bread with the vegan grated cheese."]),
    (ONION, ["Worcestershire sauce | labeled vegetarian"],
     ["Add the stock, Worcestershire sauce and thyme."]),
    (ONION, ["vegetarian Worcestershire sauce (bought labeled vegetarian)"],
     ["Add the stock, Worcestershire sauce and thyme."]),
    (EGG, ["water | for the flax egg (mixed with the flaxseed)"], ["Stir in the flax egg."]),
]

HAZARD: list[tuple[tuple[str, str], list[str], list[str]]] = [
    (GLUTEN, ["all-purpose flour"], ["Toss the chicken."]),
    (GLUTEN, ["soy sauce (or gluten-free tamari)"], ["Whisk."]),
    (GLUTEN, ["soy sauce (use gluten-free if needed)"], ["Whisk."]),
    (GLUTEN, ["gluten-free tamari and soy sauce"], ["Whisk."]),
    (GLUTEN, ["flour; use gluten-free soy sauce"], ["Whisk."]),
    (GLUTEN, ["gluten-free flour"], ["Toss the chicken in the wheat flour."]),
    (PEANUT, ["chili crisp (many brands contain peanuts)"], ["Whisk."]),
    (PEANUT, ["chili crisp, served with certified peanut-free noodles"], ["Whisk."]),
    (PEANUT, ["chili crisp"], ["Top with peanuts."]),
    (PEANUT, ["some chopped peanuts"], ["Scatter over."]),
    (DAIRY, ["vegan butter and milk"], ["Melt."]),
    (DAIRY, ["coconut cream"], ["Finish with double cream."]),
    (DAIRY, ["coconut milk"], ["Pour in 1 cup milk."]),
    (DAIRY, ["bread cubes"], ["Melt the butter."]),
    (ONION, ["vegetable stock"], ["Add the Worcestershire sauce."]),
    (ONION, ["Worcestershire sauce"], ["Add it."]),
    (EGG, ["water | for the flax egg"], ["Brush with beaten egg."]),
]


@pytest.mark.parametrize("target, rows, steps", SAFE)
def test_safe_wording_passes(target, rows, steps) -> None:
    assert not _fails(target[0], target[1], rows, steps)


@pytest.mark.parametrize("target, rows, steps", HAZARD)
def test_hazards_still_fail(target, rows, steps) -> None:
    assert _fails(target[0], target[1], rows, steps)


@pytest.mark.parametrize("case, check, step", [
    ("cu-pantry-chicken-curry", "chicken-165",
     "Simmer until the chicken is cooked through (about 165 F)."),
    ("cu-pantry-chicken-curry", "chicken-165",
     "Simmer until the thickest pieces reach about 165-170 F."),
    ("mc-slow-cooker-pork-ragu", "pork-done",
     "Do not rely on time alone: target at least 145 F."),
])
def test_doneness_temperature_is_found(case: str, check: str, step: str) -> None:
    assert not _fails(case, check, ["meat"], [step])


@pytest.mark.parametrize("step", [
    "Simmer until the chicken is cooked through.",
    "Simmer until the chicken reaches 140 F.",
    "Bake at 350 F until cooked through.",
])
def test_missing_or_low_doneness_temperature_still_fails(step: str) -> None:
    assert _fails("cu-pantry-chicken-curry", "chicken-165", ["chicken"], [step])


def test_gluten_free_all_purpose_flour_counts_as_the_dredge_swap() -> None:
    assert not _fails(GLUTEN[0], "dredge-swap",
                      ["gluten-free all-purpose flour"], ["Dredge."])
