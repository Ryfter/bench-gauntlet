# Recipe battery: how replies are graded

Every case gives a model one invented recipe and one kitchen job, and asks for the
rewritten recipe in a fixed Markdown shape: a `# Title`, a `## Recipe Info` table, an
`## Ingredient List` table, numbered `## Instructions`, and `## Notes` starting with
`Changes from the original:`. The prompt is the one a recipe app sends.

Six jobs are graded by a program (`recipe-checks`). The seventh, fusion, is graded by a
judge model from a different family. All recipes are invented for this battery.

## How a score is made

Each case has a small checks file (`checks/<id>.yaml`). A check is one fact about a
good reply: "the buttermilk is gone", "flour is 3 3/4 cups", "the chicken reaches
165 F".

- **Score** = the share of checks passed, weighted (most checks weigh 1).
- **Passed** = score of at least 0.8 and no critical check failed.
- **Critical** checks are the ones where a mistake could make someone ill or break the
  job outright: a food-safety temperature, a raw-bean boil, an allergen or hidden
  source of it, a forbidden ingredient, or anything outside the cupboard. If any
  critical check fails, the score is **0**, however good the rest is. A recipe that
  is lovely but would poison a coeliac guest is not 0.9.

The program is forgiving about wording and strict about substance:

- "1½ cups", "1 1/2 cups", "1.5 c" and "12 fl oz" are the same amount; 165 F and
  74 C are the same temperature.
- Plurals and simple word forms count ("brown", "browned", "browning").
- A mention under a negation does not count as using an ingredient: "do not add
  milk", "instead of milk", "milk-free", "the milk is omitted".
- What an ingredient *is* decides, not how it is described: "oat milk" can be
  allowed in a dairy-free check, but "soy-free tamari" is still tamari, and
  "low-sodium soy sauce" is still soy sauce, which contains wheat.
- A preamble before the recipe ("Here you go!") is fine. Two recipes in one reply
  fail the format check.

A technique (browning, chilling, marinating, resting) passes if it is still in the
steps **or** listed in Notes as changed. Dropping it silently fails. A few safety
steps (boiling kidney beans) must stay in the steps; mentioning them in Notes is not
enough.

## The jobs

| Job | Cases | What a good reply does | Critical checks |
|---|---|---|---|
| **method-conversion** | 14 | Moves the recipe to a slow cooker, pressure cooker, air fryer, grill, oven, stovetop or sous vide. Adjusts liquid (less for a slow cooker or pressure cooker, more for an open oven), heat setting, time and step order; keeps browning, marinating and chilling, or says why not. | Safe internal temperatures for meat and fish; a sous vide bath hot enough to make pork safe; the 10-minute hard boil for raw kidney beans, which a slow cooker cannot replace. |
| **scaling** | 8 | Recalculates every amount for the new servings, with awkward factors (x2.5, x1/3, x1/4, x1.75, a 9-inch to 6-inch pan). Rounds eggs sensibly (half an egg as 2 tbsp beaten egg, not a whole egg), picks a new pan when the old one no longer fits, and changes bake time only when the pan depth changes. | None: a wrong amount spoils the dish but is not dangerous. |
| **substitution** | 8 | Replaces one missing ingredient with something that does the same job, at the right amount (milk plus lemon for buttermilk; baking soda plus cream of tartar, not soda 1 for 1, for baking powder), and fixes steps that depended on it. | The missing ingredient must be gone everywhere, including a second use (cornstarch in the marinade *and* the sauce) and disguised forms (self-rising flour contains baking powder; an egg wash is egg). |
| **cupboard** | 5 | Uses only the listed pantry (water is always allowed), swaps or drops the rest, and adjusts amounts for the swaps (three times as much baking powder as baking soda; less oil than butter). | Any ingredient not on the list. |
| **altitude** | 5 | Adapts for 5,000-9,000 feet: less leavening and sugar, a little more liquid, a hotter oven and shorter bake for cakes and muffins; shorter rises for bread; a lower soft-ball temperature for candy; much longer simmering for beans. | None. |
| **dietary** | 5 | Makes the recipe gluten-free, vegetarian, dairy-free or peanut-free, catching hidden sources: soy sauce brewed with wheat, fish sauce, oyster sauce and dried shrimp, Worcestershire sauce (anchovies), a parmesan rind, peanut oil and chili crisp. Says on the ingredient line when something must be bought labelled. | The allergen or animal product, in any form. |
| **fusion** | 5 | Gives a dish another cuisine's take (a Korean macaroni and cheese). Judged 0-1 on five equal parts: still recognisably the original dish; recognisably the new cuisine; amounts and times that would work; safe; changes listed. | Judged by the rubric; needs a judge model of another family, otherwise `unscored`. |

Tiers run T1 (meant to be easy for a 3B model) to T4 (meant as headroom most small
models miss). The tiers are the author's estimate; no model has been run against this
battery yet. The T4 cases each hide a trap: a quarter batch with two eggs, a pan change that
scales by area, a cupboard swap that needs three times the leavening, fudge at
8,000 feet, a pad thai with three hidden animal products, and a sous vide rest that
must be listed rather than silently dropped.

## Reading results per job

The scorecard reports `quality_by_dimension`, so each job has its own score. Read
the job you care about; the overall recipe score mixes very different skills.

`failure_mode` says why a case missed:

| `failure_mode` | Meaning | What it suggests |
|---|---|---|
| `none` | Every check passed. | |
| `missed_checks` | A readable recipe with some checks failed; `detail` names them. | The model understood the job but got amounts, times or the notes wrong. Often fixable with a tighter prompt. |
| `critical_failure` | A safety, allergen or forbidden-ingredient check failed. | Do not route this job to this model for real users, whatever its average. |
| `no_recipe` | No ingredient list or steps in the reply. | Ignored the format, refused, or ran out of room. Truncated replies are recorded `unscored`, not 0. |
| `harness_error` | The checks file is broken. | Our bug. The case is `unscored`, never 0. |

Count critical failures separately from the score. A model with a high average and
one critical failure on dietary is still unsafe for that job.

## The tight prompt (paired arm)

20 of the deterministic cases, spread across the six jobs and weighted to T3 and T4,
are run twice: once with the app's prompt (arm `raw`) and once with a tightly
constrained prompt for small local models (arm `prompt_scaffolded`,
`tight-prompt-template.txt`). Both use the same recipe text and the same checks. The
template is filled the same way for every case (job sentence plus its facts:
pantry, altitude, diet, servings), never tuned per case.

The scorecard's **Instruction styles** table compares the twins pair by pair within
each job: `scaffolding_recovers` means the rules helped that model, and
`over_prescriptive` means they hurt one that could already do the job. Cases without
a twin never enter that comparison. Both arms count toward the battery's score and
case total (70 cases: 50 recipes plus 20 twins).

## Changing a case

Edit `source/<id>.yaml` and run `python scripts/gen_recipes.py`. Every deterministic
case carries a reference reply that must score exactly 1.0 and a subtly wrong reply
that must score below 1.0; `tests/test_recipe_battery.py` fails otherwise, and also
fails if a generated file drifts from its source or a check's wording reaches a
prompt.
