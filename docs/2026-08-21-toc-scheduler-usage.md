# ToC scheduler — wiring guide

`gauntlet/toc_scheduler.py` is **pure** (no network). Placement is wired into
`execute_plan` behind **`--planner toc`**; the default planner is still
`sequencer`. Live multi-box wall-clock validation (firefly + wraith2) has **not**
been run — do not un-busy both `firefly-lms` and `firefly-oll`.

## What it does

`plan_placement(boxes, cells) -> TocPlacementPlan` orders work into box batches:

1. **Critical** cells → strongest available box (exclusive)
2. **Heavy** non-critical (cost ≥ 5) → strongest **broad** box (exclusive)
3. **Cheap** cells → **tight** boxes, co-packed when `vram_gb` fits
4. **Busy** boxes skipped; affinity-pinned cells on a busy box → `deferred`

Inputs: `TocBox` (`id`, `vram_gb`, `usage_class`, `busy`), `TocCell` (`model`, `context`, `battery`/capability, `estimated_cost` or `weight`, `critical`, `vram_gb`, optional `box_id` affinity).

## Current vs ToC planner

| Layer | Default (`sequencer`) | `--planner toc` |
|---|---|---|
| Planner | `sequencer.plan_run` — profile-outer, battery-inner | `toc_scheduler.plan_placement` via `toc_adapter.plan_toc_run` |
| Config | `GauntletConfig.boxes` + `targets.yaml` | same; `box_to_toc` maps `Box` → `TocBox` |
| Footprint | `sequencer.estimate_footprint_gb` | reused as `TocCell.vram_gb` |
| Execution | `runner.execute_plan` iterates `LoadGroup` | same loop; ToC batches mapped back to `LoadGroup` |
| Affinity | cell stays on its configured target/box | **pinned** — a model is not sent to a target that does not host it |

## Adapter (`gauntlet/toc_adapter.py`)

- `box_to_toc(b: Box) -> TocBox` — scheduler fields only (no hardware label).
- `planned_cell_to_toc(c, footprint, critical=False) -> TocCell` — `capability` → `battery`; `box_id` is affinity.
- `plan_toc_run(config, batteries, footprints=..., critical_models=...) -> SequencePlan` — `build_cells` → `plan_placement` → `LoadGroup`s.

**Critical flag** (until pipeline economics supplies weights): `code-gen` at the run's highest context, or model ids passed as repeatable `--critical-model`.

**Not in this slice:** `sequence_hints.json` sidecar (contract §2c is still optional); live inference validation.

## CLI gate

```
gauntlet run --planner toc [--critical-model <id>] ...
```

Unknown `--planner` values exit 1. Default is `sequencer`. `Cell.quality` is never mutated by placement.

## Tests

- `tests/test_toc_scheduler.py` — pure placement
- `tests/test_toc_adapter.py` — adapter round-trip + `execute_plan` smoke with two mock boxes (busy deferral, tight co-pack). No live endpoints.
- `tests/test_cli_run.py` — `--planner` help, default, `toc` passthrough, unknown value

## Still later

Validate on firefly (5090 broad) + wraith2 (2070 tight) — never un-busy both `firefly-lms` and `firefly-oll`. Cross-box reassignment (drop affinity so critical work can move) waits on that validation.

## Related

- Contract: `docs/superpowers/specs/2026-08-21-discriminative-scoring-v2-contract.md` §2c
- Roadmap: `docs/superpowers/plans/2026-07-04-discriminative-scoring-v2-plan.md` §5
- Decision: `docs/2026-08-23-toc-adapter-wire.md`
