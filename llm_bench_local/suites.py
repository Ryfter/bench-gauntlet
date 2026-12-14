"""Run sizes: quick, medium, full.

Pure — no HTTP. A suite takes a sample of every battery's cases. The sample is a
prefix of one fixed ordering, so quick is inside medium and medium is inside full,
and the same case list comes out on every machine.
"""
from __future__ import annotations

from collections import Counter

from llm_bench_local.battery import Battery, Case

SUITE_IDS: tuple[str, ...] = ("quick", "medium", "full")

# Cases per capability; 0 leaves the battery out.
_CAPS: dict[str, dict[str, int]] = {
    "quick": {
        "classify": 3, "commit-msg": 3, "extract-json": 2, "reasoning": 3,
        "code-debug": 3, "code-gen": 8, "code-transform": 3, "ocr-repair": 2,
        "judge": 0, "prompt-lab": 0, "summarize-short": 0, "summarize-long": 0,
        "synthesize": 0, "write-formal": 0, "write-personal": 0,
        "write-scientific": 0,
        # 0 keeps quick runs comparable with cards made before the battery.
        "recipes": 0,
    },
    "medium": {
        "code-gen": 24, "code-debug": 6, "code-transform": 6, "prompt-lab": 12,
        "judge": 4, "extract-json": 4, "ocr-repair": 4, "summarize-short": 4,
        "summarize-long": 3, "synthesize": 3, "write-formal": 2,
        "write-personal": 2, "write-scientific": 2,
        # 12 of the 70 recipe cases: every job at least once across the
        # tiers, with tight-prompt twins kept as pairs (see _units).
        "recipes": 12,
    },
}
# For capabilities not listed above, including a user's own batteries.
_DEFAULT_CAP = {"quick": 2, "medium": 5}


def resolve_suite(name: str) -> str:
    key = name.strip().lower()
    if key == "gauntlet":  # the full stress run keeps the old name
        key = "full"
    if key not in SUITE_IDS:
        raise ValueError(f"unknown suite {name!r}. Choose from: {', '.join(SUITE_IDS)}")
    return key


def _units(cases: list[Case]) -> list[list[Case]]:
    """Cases that must be taken together: every wrapper of one prompt-lab task,
    and both twins of a paired case (`pair`)."""
    wrapped = {c.dimension for c in cases
               if c.arm != "raw" and c.dimension and not c.pair}
    units: dict[str, list[Case]] = {}
    for case in cases:
        if case.pair:
            key = f"pair:{case.pair}"
        elif case.dimension in wrapped:
            key = f"task:{case.dimension}"
        else:
            key = f"case:{case.id}"
        units.setdefault(key, []).append(case)
    return list(units.values())


def _sample(cases: list[Case], cap: int) -> list[Case]:
    """Take up to `cap` cases, rotating through tiers and favouring new dimensions."""
    by_tier: dict[str, list[list[Case]]] = {}
    for unit in _units(cases):
        by_tier.setdefault(unit[0].tier, []).append(unit)
    seen: Counter[str | None] = Counter()
    picked: set[str] = set()
    while len(picked) < cap and any(by_tier.values()):
        for tier in sorted(by_tier):
            pool = by_tier[tier]
            if not pool or len(picked) >= cap:
                continue
            # min() keeps file order among equally unseen dimensions.
            unit = min(pool, key=lambda u: seen[u[0].dimension])
            pool.remove(unit)
            seen[unit[0].dimension] += 1
            picked.update(c.id for c in unit)
    return [c for c in cases if c.id in picked]


def select_suite(batteries: list[Battery], suite: str) -> list[Battery]:
    """The batteries and cases that make up `suite`."""
    suite = resolve_suite(suite)
    if suite == "full":
        return list(batteries)
    out: list[Battery] = []
    for battery in batteries:
        cap = _CAPS[suite].get(battery.capability, _DEFAULT_CAP[suite])
        cases = battery.cases
        if suite == "quick":
            # A quick run must work with a single model loaded: no judge needed.
            cases = [c for c in cases if c.scoring != "judge"]
        chosen = _sample(cases, cap)
        if chosen:
            out.append(battery.model_copy(update={"cases": chosen}))
    return out
