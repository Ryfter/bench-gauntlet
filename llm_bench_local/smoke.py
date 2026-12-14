"""Fast smoke-run battery selection for first-time endpoint verification."""
from __future__ import annotations

from llm_bench_local.battery import Battery

# Deterministic, fast scorers — one case each keeps smoke runs to a few minutes.
SMOKE_CAPABILITIES: tuple[str, ...] = ("commit-msg", "extract-json")
DEFAULT_SMOKE_CASES_PER_BATTERY = 1


def batteries_for_smoke(
    batteries: list[Battery],
    *,
    max_cases_per_battery: int = DEFAULT_SMOKE_CASES_PER_BATTERY,
) -> list[Battery]:
    """Return a small subset of batteries/cases suitable for a quick connectivity check."""
    if not batteries:
        return []

    by_cap = {b.capability: b for b in batteries}
    selected: list[Battery] = []
    for cap in SMOKE_CAPABILITIES:
        bat = by_cap.get(cap)
        if bat is None or not bat.cases:
            continue
        n = max(1, min(max_cases_per_battery, len(bat.cases)))
        selected.append(bat.model_copy(update={"cases": bat.cases[:n]}))

    if selected:
        return selected

    # Fallback: first battery with at least one case.
    for bat in batteries:
        if bat.cases:
            n = max(1, min(max_cases_per_battery, len(bat.cases)))
            return [bat.model_copy(update={"cases": bat.cases[:n]})]
    return []
