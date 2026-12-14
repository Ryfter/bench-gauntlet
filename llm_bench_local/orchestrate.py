"""Multi-target orchestration. Runs every configured target, different machines in
parallel, collects cells, and reports a compact
best-per-capability summary — keeping frontier-model context costs minimal."""
from __future__ import annotations

import threading
from collections import defaultdict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from llm_bench_local import __version__, errors
from llm_bench_local.config import machine_of
from llm_bench_local.models import Cell, RunMeta
from llm_bench_local.runner import RunPaths, execute_plan, validate_run_component, write_meta

if TYPE_CHECKING:
    from llm_bench_local.battery import Battery
    from llm_bench_local.config import LLMBenchConfig


def _run_target(
    target_name: str,
    config: LLMBenchConfig,
    batteries: list[Battery],
    run_id: str,
    base_dir: str,
    api_key: str | None,
    is_busy: Callable[[str], bool] | None = None,
) -> tuple[str, list[Cell]]:
    """Run all batteries for one target in a thread. Returns (target_name, cells)."""
    from llm_bench_local.client import OpenAIClient

    target_cfg = config.model_copy(update={
        "models": [m for m in config.models if m.target == target_name]
    })
    paths = RunPaths.for_run_id(run_id, namespace=target_name)

    def factory(base_url: str) -> OpenAIClient:
        return OpenAIClient(base_url=base_url, api_key=api_key)

    cells = execute_plan(target_cfg, batteries, paths, base_dir=base_dir,
                         client_factory=factory, is_busy=is_busy)
    meta = RunMeta(
        id=run_id,
        date=datetime.now(UTC).strftime("%Y-%m-%d"),
        gauntlet_version=__version__,
    )
    write_meta(paths, meta)
    return target_name, cells


def machine_groups(config: LLMBenchConfig, target_names: list[str]) -> list[list[str]]:
    """Targets that share a GPU: same URL host, or same box id. A machine with two
    cards is treated as one, which costs time and never overflows memory."""
    groups: list[tuple[set[tuple[str, str]], list[str]]] = []
    for name in target_names:
        target = config.target_by_name(name)
        assert target is not None  # config validation resolves model targets
        keys = {("host", machine_of(target.base_url))}
        if target.box:
            keys.add(("box", target.box))
        members = [name]
        for group in [g for g in groups if g[0] & keys]:
            groups.remove(group)
            keys |= group[0]
            members = group[1] + members
        groups.append((keys, members))
    order = {name: i for i, name in enumerate(target_names)}
    return sorted((sorted(m, key=order.__getitem__) for _k, m in groups),
                  key=lambda m: order[m[0]])


def orchestrate(
    config: LLMBenchConfig,
    batteries: list[Battery],
    run_id: str,
    base_dir: str,
    api_key: str | None,
    progress_cb=None,
    is_busy: Callable[[str], bool] | None = None,
) -> list[Cell]:
    """Fan out to all unique targets in parallel; return merged cell list.

    progress_cb(target_name, n_cells, error) is called as each target finishes.
    """
    validate_run_component(run_id)
    target_names = list(dict.fromkeys(m.target for m in config.models))
    if not target_names:
        raise errors.LLMBenchError("config has no runnable models")
    all_cells: list[Cell] = []

    # Machines run side by side; the servers on one machine take turns, so only
    # one model is ever resident per card.
    locks = {name: lock
             for group in machine_groups(config, target_names)
             for lock in [threading.Lock()]
             for name in group}

    def take_turns(name: str) -> tuple[str, list[Cell]]:
        with locks[name]:
            return _run_target(name, config, batteries, run_id, base_dir, api_key,
                               is_busy)

    with ThreadPoolExecutor(max_workers=len(target_names)) as pool:
        futures = {
            pool.submit(take_turns, t): t
            for t in target_names
        }
        for fut in as_completed(futures):
            target = futures[fut]
            try:
                _, cells = fut.result()
                all_cells.extend(cells)
                if progress_cb:
                    progress_cb(target, len(cells), None)
            except Exception as exc:
                # With no callback the failure has nowhere to go, so it propagates.
                if progress_cb is None:
                    raise
                progress_cb(target, 0, exc)

    return all_cells


def compact_summary(cells: list[Cell]) -> str:
    """Render a compact best-per-capability table for reporting back to a
    frontier model — ~one line per capability instead of one line per cell."""
    by_cap: dict[str, list[Cell]] = defaultdict(list)
    for c in cells:
        if c.quality is not None:
            by_cap[c.capability].append(c)

    if not by_cap:
        return "(no scored cells — all errored or unscored)"

    col_model = 34
    header = (f"{'capability':<18} {'champion':<{col_model}} "
              f"{'quality':>7} {'pass':>5} {'tok/s':>6}  box")
    sep = "─" * len(header)
    rows = [header, sep]

    for cap in sorted(by_cap):
        best = sorted(
            by_cap[cap],
            key=lambda c: (
                -(c.quality or 0),
                -(c.pass_rate or 0),
                # Final tie-breaker is lexicographic and independent of
                # as_completed / input order.
                c.model,
                c.box,
                c.context,
            ),
        )[0]
        tps = f"{best.tokens_per_s:.0f}" if best.tokens_per_s else "—"
        model = best.model
        if len(model) > col_model:
            model = model[: col_model - 1] + "…"
        rows.append(
            f"{cap:<18} {model:<{col_model}} "
            f"{best.quality or 0:>7.2f} {best.pass_rate or 0:>5.2f} {tps:>6}  {best.box}"
        )

    all_caps = {c.capability for c in cells}
    for cap in sorted(all_caps - set(by_cap)):
        rows.append(f"{cap:<18} (unscored)")

    return "\n".join(rows)
