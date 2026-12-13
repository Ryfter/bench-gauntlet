# Prompt lab — measuring instruction wrappers, not hoping they help

**Date:** 2026-08-23
**Branch:** `WT-bg-toc-wire`

---

## Decision

Ship a `prompt-lab` battery that runs the **same eight tasks** under three
wrappers (`raw`, format-locked `prompt_scaffolded`, one-shot `few_shot`) with
**identical scorers**, and report the delta on the scorecard.

| | |
|---|---|
| **Choice** | Pair arms *inside one battery* (one cell, `quality_by_arm` + `instruction_deltas`). Keep `Cell.quality` as the mean across arms. Negative delta is a first-class `over_prescriptive` read. |
| **Why** | D-2026-06-30c already showed that extra format instructions can do nothing for a capability gap and can *hurt* a model that already knew the pattern. A lab that only reports "did scaffolding go up?" would hide the backfire. One run is enough to learn; a second full battery pass (raw-vs-scaffolded item #3) can still land later for code-gen. |
| **Rejected** | Making format-lock the default prompt on every battery (would bake the thing we are trying to measure). Splitting each arm into its own Cell (explodes the scorecard and changes the resume key). Scoring few-shot with a schema that the example itself satisfies (the model could copy Jonah Hale and look brilliant). |

Thresholds: floor 0.10, eps 0.05, matching the stamped v2 contract.

Job batteries added in the same slice (`summarize-long`, `synthesize`, three
write registers, `code-transform`, `ocr-repair`) are ordinary single-arm cells.
They widen *what we ask*, not how we wrap the ask.
