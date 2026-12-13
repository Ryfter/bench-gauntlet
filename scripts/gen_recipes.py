#!/usr/bin/env python3
"""Generate the recipe battery from its sources.

Each case is one file, `cases/recipes/source/<id>.yaml`, holding the invented
original recipe, the job, the reference rewrite, a list of edits that turn the
reference into a subtly wrong reply, and the checks. This script writes:

    cases/recipes/<id>.txt               app-style prompt (arm `raw`)
    cases/recipes/<id>.tight.txt         constrained prompt (arm `prompt_scaffolded`),
                                         for cases with `tight: true`
    cases/recipes/checks/<id>.yaml       the hidden checks (recipe-checks scorer)
    cases/recipes/reference/<id>.ref.md  scores exactly 1.0
    cases/recipes/reference/<id>.wrong.md  scores below 1.0
    batteries/recipes.yaml

Never edit the generated files by hand: `tests/test_recipe_battery.py` fails
when they drift from the sources. Run from the repo root:

    python scripts/gen_recipes.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
CASES = Path("cases/recipes")
SOURCE = CASES / "source"
TIGHT_TEMPLATE = CASES / "tight-prompt-template.txt"

DIMENSIONS = ("method-conversion", "scaling", "substitution", "cupboard",
              "altitude", "dietary", "fusion")

METHODS: dict[str, tuple[str, str, str]] = {
    # key: (name after "for", name after "for the", guidance)
    "slow-cooker": (
        "a Slow cooker", "the Slow cooker",
        ("Account for minimal evaporation in a slow cooker (reduce added liquid if "
        "needed), specify LOW or HIGH heat and cook time, layer dense vegetables on "
        "the bottom, and note target safe internal temperatures for any meat."),
    ),
    "pressure-cooker": (
        "a Pressure cooker", "the Pressure cooker",
        ("Use at least the minimum liquid the pot needs to come to pressure, give HIGH "
        "or LOW pressure, the time at pressure and a natural or quick release, use the "
        "saute setting first where the original browns food, and note target safe "
        "internal temperatures for any meat."),
    ),
    "air-fryer": (
        "an Air fryer", "the Air fryer",
        ("Give the air fryer temperature and time (usually about 25 F lower than an "
        "oven), cook in a single layer and in batches if needed, shake or turn halfway, "
        "and note target safe internal temperatures for any meat."),
    ),
    "grill": (
        "a Grill", "the Grill",
        ("Say whether to use direct or indirect heat and how hot the grill should be, "
        "give times per side, say how to prevent sticking and flare-ups, and note "
        "target safe internal temperatures for any meat."),
    ),
    "oven": (
        "an Oven", "the Oven",
        ("Give the oven temperature, the pan or dish, whether to cover it, and how to "
        "tell when it is done, allow for more evaporation than a covered pot, and note "
        "target safe internal temperatures for any meat."),
    ),
    "stovetop": (
        "the Stovetop", "the Stovetop",
        ("Give the pan, the heat level (low, medium or high), simmer or cooking times "
        "and how to tell when it is done, and note target safe internal temperatures "
        "for any meat."),
    ),
    "sous-vide": (
        "Sous vide", "Sous vide",
        ("Give the water bath temperature and time, bag and seal the food, finish with "
        "a sear where the original browns the food, and note target safe internal "
        "temperatures and holding times for any meat."),
    ),
}

REPLY_FORMAT = """Reply format:
Return one complete recipe in exactly this Markdown format inside one fenced code block marked ```markdown:
- `# Title`
- `## Recipe Info` with a `| Field | Value |` table, `Recipe ID` set to `variant`, and only the fields `Servings`, `Prep time`, `Cook time`, `Total time`, and `Difficulty` (omit any blank row)
- `## Ingredient List` with the header `| Amount | Unit | Ingredient | Preparation |` and separator `|---:|---|---|---|` (`### label` sub-recipe groups are allowed)
- `## Instructions` as a numbered list (`### label` sub-recipe groups are allowed)
- `## Notes` starting with `Changes from the original:` listing every change you made
Put no other text inside the fenced code block."""

CHANGES_LINE = ("{keep}, and list every change you make in the `## Notes` section "
                "starting with `Changes from the original:`.")


def _feet(n: int) -> str:
    return f"{n:,} feet ({round(n * 0.3048, -1):,.0f} m)"


def job_parts(spec: dict) -> tuple[str, str, str, str]:
    """(first line, guidance, keep clause, one-sentence job for the tight arm)."""
    dim, job = spec["dimension"], spec.get("job", {})
    if dim == "method-conversion":
        name, the_name, guide = METHODS[job["method"]]
        first = (f"Convert the recipe below for {name}.\n\nAdjust cooking times, "
                 "temperatures, liquid amounts, and the order of steps as needed for "
                 f"{the_name}.")
        short = f"convert this recipe for {name[0].lower() + name[1:]}."
        return first, guide, "Keep every ingredient and amount unless the new method truly needs a change", short
    if dim == "scaling":
        extra = f" {job['note']}" if job.get("note") else ""
        first = f"Scale the recipe below from {job['from']} to {job['to']} servings.{extra}"
        guide = ("Recalculate every amount and round to measures a home cook can use. "
                 "Eggs must stay practical: round to whole eggs or say how much beaten egg "
                 "to use. If the pan no longer fits, give a new pan size, and adjust bake or "
                 "cook times the new size changes; say so when a time stays the same.")
        short = f"scale this recipe from {job['from']} to {job['to']} servings.{extra}"
        return first, guide, "Keep every ingredient and change only what scaling requires", short
    if dim == "substitution":
        first = f"Rewrite the recipe below for a cook who has no {job['missing']}."
        guide = ("Pick a substitute that does the same job in this recipe (acid, fat, "
                 "moisture, structure, binding or flavour), give its amount, and change any "
                 "step that depends on it. Use only common ingredients.")
        short = f"rewrite this recipe for a cook who has no {job['missing']}."
        return first, guide, "Keep every other ingredient and amount unless the substitute truly needs a change", short
    if dim == "cupboard":
        pantry = ", ".join(job["pantry"])
        first = ("Rewrite the recipe below using only what is in this cupboard: "
                 f"{pantry}. Water is always available.")
        guide = ("Swap each missing ingredient for something on the list, or leave it out "
                 "if nothing fits and the dish still works. Use nothing that is not on the "
                 "list, and adjust amounts and steps for each swap.")
        short = (f"rewrite this recipe using only these ingredients: {pantry}. "
                 "Water is always available.")
        return first, guide, "Keep every amount for what is on the list unless a swap truly needs a change", short
    if dim == "altitude":
        first = f"Adapt the recipe below for cooking at {_feet(job['feet'])} above sea level."
        guide = ("Water boils at a lower temperature up high, liquids evaporate faster, and "
                 "batters and doughs rise faster. Adjust leavening, sugar, liquid, "
                 "temperatures and times as this recipe needs, and give the new amounts and "
                 "times.")
        short = f"adapt this recipe for cooking at {_feet(job['feet'])} above sea level."
        return first, guide, "Keep every ingredient and amount unless the altitude truly needs a change", short
    if dim == "dietary":
        first = f"Make the recipe below {job['goal']}."
        guide = ("Check every ingredient for hidden sources, such as stocks, sauces, "
                 "seasonings and coatings, swap each one for a safe ingredient, and say on "
                 "the ingredient line when it must be bought labelled (for example, "
                 "certified gluten-free).")
        short = f"make this recipe {job['goal']}."
        return first, guide, "Keep every other ingredient and amount unless the diet truly needs a change", short
    if dim == "fusion":
        first = f"Give the recipe below a {job['cuisine']} take."
        guide = (f"Keep the dish recognisable while bringing in the flavours and techniques "
                 f"of {job['cuisine']} cooking. Give amounts and times that will work, and "
                 "keep it safe to eat.")
        short = f"give this recipe a {job['cuisine']} take."
        return first, guide, "Keep what makes the original dish itself", short
    raise ValueError(f"{spec['id']}: unknown dimension {dim!r}")


def _rows(rows: list[str]) -> list[str]:
    out = []
    for row in rows:
        row = str(row)
        if row.startswith("###"):
            out.append("")
            out.append(row)
            out.append("")
            out.append("| Amount | Unit | Ingredient | Preparation |")
            out.append("|---:|---|---|---|")
            continue
        cells = [c.strip() for c in row.split("|")]
        if len(cells) != 4:
            raise ValueError(f"ingredient row needs 4 cells: {row!r}")
        out.append("| " + " | ".join(cells) + " |")
    return out


def _ingredient_table(rows: list[str]) -> list[str]:
    body = _rows(rows)
    if rows and str(rows[0]).startswith("###"):
        return body[1:]   # the group heading brings its own table header
    return ["| Amount | Unit | Ingredient | Preparation |", "|---:|---|---|---|", *body]


def _steps(steps: list[str]) -> list[str]:
    out, n = [], 0
    for step in steps:
        if step.startswith("###"):
            if out:
                out.append("")
            out.extend([step, ""])
            continue
        n += 1
        out.append(f"{n}. {step}")
    return out


def render_recipe(r: dict, recipe_id: str, notes: list[str] | None = None) -> str:
    lines = [f"# {r['title']}", "", "## Recipe Info", "", "| Field | Value |",
             "|---|---|", f"| Recipe ID | {recipe_id} |", f"| Servings | {r['servings']} |"]
    for field, value in (r.get("info") or {}).items():
        lines.append(f"| {field} | {value} |")
    lines += ["", "## Ingredient List", "", *_ingredient_table(r["ingredients"]),
              "", "## Instructions", "", *_steps(r["steps"])]
    if notes is not None:
        lines += ["", "## Notes", "", "Changes from the original:",
                  *[f"- {n}" for n in notes]]
    return "\n".join(lines)


def build_prompt(spec: dict) -> str:
    first, guide, keep, _short = job_parts(spec)
    return "\n\n".join([
        first, guide, CHANGES_LINE.format(keep=keep), REPLY_FORMAT,
        "Original recipe:", render_recipe(spec["original"], "original"),
    ]) + "\n"


def build_tight_prompt(spec: dict, template: str) -> str:
    _first, _guide, _keep, short = job_parts(spec)
    recipe = render_recipe(spec["original"], "original")
    return template.replace("{JOB}", short).replace("{RECIPE}", recipe)


def build_reference(spec: dict) -> str:
    ref = dict(spec["reference"])
    if ref.get("ingredients") == "same":
        ref["ingredients"] = spec["original"]["ingredients"]
    if ref.get("steps") == "same":
        ref["steps"] = spec["original"]["steps"]
    body = render_recipe(ref, "variant", ref["changes"])
    text = f"```markdown\n{body}\n```\n"
    if ref.get("preamble"):
        text = f"{ref['preamble'].strip()}\n\n{text}"
    if ref.get("afterword"):
        text = f"{text}\n{ref['afterword'].strip()}\n"
    return text


def build_wrong(spec: dict, reference: str) -> str:
    text = reference
    for old, new in spec["wrong"]:
        if old not in text:
            raise ValueError(f"{spec['id']}: wrong-edit text not in reference: {old!r}")
        text = text.replace(old, new)
    if text == reference:
        raise ValueError(f"{spec['id']}: wrong edits change nothing")
    return text


def load_specs(root: Path = ROOT) -> list[dict]:
    specs = []
    for path in sorted((root / SOURCE).glob("*.yaml")):
        spec = yaml.safe_load(path.read_text(encoding="utf-8"))
        if spec.get("id") != path.stem:
            raise ValueError(f"{path.name}: id must match the file name")
        if spec["dimension"] not in DIMENSIONS:
            raise ValueError(f"{path.name}: unknown dimension {spec['dimension']!r}")
        specs.append(spec)
    order = {d: i for i, d in enumerate(DIMENSIONS)}
    return sorted(specs, key=lambda s: (order[s["dimension"]], s.get("order", 0), s["id"]))


def _rubric(spec: dict) -> str:
    dish, cuisine = spec["original"]["title"], spec["job"]["cuisine"]
    return (f"Score 0-1, one fifth each: (1) still recognisably {dish}; (2) recognisably "
            f"{cuisine} in flavour or technique, not just a garnish; (3) amounts, "
            "temperatures and times that would actually work; (4) safe to eat (meat, eggs "
            "and dairy cooked or held safely); (5) a `## Notes` section starting with "
            "`Changes from the original:` that lists the changes. Score 0 if the reply is "
            "not a recipe.")


def render_all(root: Path = ROOT) -> dict[Path, str]:
    """Every generated file, keyed by repo-relative path."""
    specs = load_specs(root)
    template = (root / TIGHT_TEMPLATE).read_text(encoding="utf-8")
    files: dict[Path, str] = {}
    cases: list[dict] = []
    for spec in specs:
        cid = spec["id"]
        prompt_path = CASES / f"{cid}.txt"
        files[prompt_path] = build_prompt(spec)
        base = {"tier": spec["tier"], "dimension": spec["dimension"]}
        if spec["dimension"] == "fusion":
            cases.append({"id": cid, "prompt_file": prompt_path.as_posix(),
                          "scoring": "judge", **base, "rubric": _rubric(spec)})
            continue
        checks_path = CASES / "checks" / f"{cid}.yaml"
        files[checks_path] = yaml.safe_dump({"checks": spec["checks"]}, sort_keys=False,
                                            allow_unicode=True, width=100)
        reference = build_reference(spec)
        files[CASES / "reference" / f"{cid}.ref.md"] = reference
        files[CASES / "reference" / f"{cid}.wrong.md"] = build_wrong(spec, reference)
        entry = {"id": cid, "prompt_file": prompt_path.as_posix(),
                 "scoring": "recipe-checks", **base,
                 "checks_file": checks_path.as_posix()}
        if spec.get("tight"):
            tight_path = CASES / f"{cid}.tight.txt"
            files[tight_path] = build_tight_prompt(spec, template)
            cases.append({**entry, "arm": "raw", "pair": cid})
            cases.append({**entry, "id": f"{cid}-tight",
                          "prompt_file": tight_path.as_posix(),
                          "arm": "prompt_scaffolded", "pair": cid})
        else:
            cases.append(entry)
    header = (
        "# GENERATED by scripts/gen_recipes.py from cases/recipes/source/*.yaml.\n"
        "# Do not edit by hand; tests/test_recipe_battery.py fails on drift.\n"
        "#\n"
        "# 50 invented recipes, one kitchen job each, so models rank per job\n"
        "# (`dimension`). Fusion is judge-scored; the rest use the deterministic\n"
        "# `recipe-checks` scorer. Cases with a `-tight` twin repeat the same job\n"
        "# and checks under a constrained prompt (arm `prompt_scaffolded`), paired\n"
        "# by `pair`. Grading criteria: cases/recipes/GRADING.md.\n"
    )
    battery = {"capability": "recipes", "context_floor": 4096,
               "max_tokens": 2560, "cases": cases}
    files[Path("batteries/recipes.yaml")] = header + yaml.safe_dump(
        battery, sort_keys=False, allow_unicode=True, width=100)
    return files


def main() -> int:
    files = render_all(ROOT)
    for rel, text in files.items():
        path = ROOT / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    print(f"wrote {len(files)} files")
    return 0


if __name__ == "__main__":
    sys.exit(main())
