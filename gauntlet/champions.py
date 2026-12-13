"""Pick per-capability local champions from scorecard cells (pure)."""
from __future__ import annotations

from collections import defaultdict

from gauntlet.models import Cell


def champions_by_capability(cells: list[Cell]) -> list[Cell]:
    """Highest-quality cell per capability (tie-break: pass_rate). Unscored caps omitted."""
    by_cap: dict[str, list[Cell]] = defaultdict(list)
    for c in cells:
        if c.quality is not None:
            by_cap[c.capability].append(c)

    out: list[Cell] = []
    for cap in sorted(by_cap):
        best = max(by_cap[cap], key=lambda c: (c.quality or 0, c.pass_rate or 0))
        out.append(best)
    return out