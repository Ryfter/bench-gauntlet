"""Map llm-bench-local config/sequencer types onto the pure ToC scheduler.

Pure — no HTTP. Cells keep their configured-box affinity so placement cannot
send a model to a target that does not host it. Cross-box reassignment waits
for multi-box wall-clock validation.

`--planner toc` is the only caller; the default run path stays `sequencer`.
"""
from __future__ import annotations

from llm_bench_local.battery import Battery
from llm_bench_local.config import Box, LLMBenchConfig
from llm_bench_local.sequencer import (
    LoadGroup,
    PlannedCell,
    SequencePlan,
    build_cells,
    estimate_footprint_gb,
)
from llm_bench_local.toc_scheduler import TocBox, TocCell, TocPlacementPlan, plan_placement


def box_to_toc(box: Box) -> TocBox:
    """Scheduler fields only — hardware labels stay on PlannedCell/LoadGroup."""
    return TocBox(
        id=box.id,
        vram_gb=box.vram_gb,
        usage_class=box.usage_class,
        busy=box.busy,
    )


def planned_cell_to_toc(
    cell: PlannedCell,
    footprint: float | None = None,
    critical: bool = False,
    estimated_cost: float | None = None,
    weight: float | None = None,
) -> TocCell:
    """capability → battery. Affinity is the cell's configured box_id."""
    return TocCell(
        model=cell.model,
        context=cell.context,
        battery=cell.capability,
        estimated_cost=estimated_cost,
        weight=weight,
        critical=critical,
        vram_gb=footprint,
        box_id=cell.box_id,
    )


def _is_critical(
    cell: PlannedCell,
    *,
    max_code_gen_ctx: int | None,
    critical_models: set[str],
) -> bool:
    if cell.model in critical_models:
        return True
    return (
        cell.capability == "code-gen"
        and max_code_gen_ctx is not None
        and cell.context == max_code_gen_ctx
    )


def _take_planned(remaining: list[PlannedCell], toc_cell: TocCell) -> PlannedCell:
    for i, pc in enumerate(remaining):
        if (
            pc.model == toc_cell.model
            and pc.context == toc_cell.context
            and pc.capability == toc_cell.battery
            and (toc_cell.box_id is None or pc.box_id == toc_cell.box_id)
        ):
            return remaining.pop(i)
    raise LookupError(
        f"no PlannedCell matching {toc_cell.model}@{toc_cell.context} "
        f"{toc_cell.battery} box={toc_cell.box_id}"
    )


def _batch_to_group(batch_cells: list[PlannedCell], exclusive: bool) -> LoadGroup:
    profiles: list[tuple[str, str, int]] = []
    seen: set[tuple[str, str, int]] = set()
    for pc in batch_cells:
        key = (pc.target, pc.model, pc.context)
        if key not in seen:
            seen.add(key)
            profiles.append(key)
    first = batch_cells[0]
    return LoadGroup(
        box_id=first.box_id,
        box_hardware=first.box_hardware,
        exclusive=exclusive,
        profiles=profiles,
        cells=batch_cells,
    )


def toc_plan_to_sequence(
    toc_plan: TocPlacementPlan,
    planned: list[PlannedCell],
) -> SequencePlan:
    """Map ToC batches back onto the LoadGroup shape execute_plan already iterates."""
    remaining = list(planned)
    groups: list[LoadGroup] = []
    for batch in toc_plan.batches:
        group_cells = [_take_planned(remaining, tc) for tc in batch.cells]
        groups.append(_batch_to_group(group_cells, batch.exclusive))
    deferred: list[PlannedCell] = []
    for tc in toc_plan.deferred:
        pc = _take_planned(remaining, tc)
        pc.deferred = True
        pc.defer_reason = tc.defer_reason
        deferred.append(pc)
    if remaining:
        raise LookupError(
            f"{len(remaining)} PlannedCell(s) unmapped after ToC placement"
        )
    return SequencePlan(groups=groups, deferred=deferred)


def plan_toc_run(
    config: LLMBenchConfig,
    batteries: list[Battery],
    footprints: dict[str, int] | None = None,
    only_models: list[str] | None = None,
    critical_models: list[str] | None = None,
) -> SequencePlan:
    """build_cells → ToC placement → SequencePlan. Busy affinity defers."""
    footprints = footprints or {}
    planned = build_cells(config, batteries, only_models=only_models)
    toc_boxes = [box_to_toc(b) for b in config.boxes]
    crit_set = set(critical_models or [])
    code_gen_ctx = [c.context for c in planned if c.capability == "code-gen"]
    max_code_gen_ctx = max(code_gen_ctx) if code_gen_ctx else None
    toc_cells = [
        planned_cell_to_toc(
            cell,
            footprint=estimate_footprint_gb(footprints.get(cell.model), cell.context),
            critical=_is_critical(
                cell, max_code_gen_ctx=max_code_gen_ctx, critical_models=crit_set
            ),
        )
        for cell in planned
    ]
    return toc_plan_to_sequence(plan_placement(toc_boxes, toc_cells), planned)
