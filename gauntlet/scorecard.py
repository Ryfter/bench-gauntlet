"""Aggregate CaseResults into a Cell, assemble a Scorecard, and emit it as
canonical JSON + a Markdown report. Private vs shared (`--share`) differ only in
whether the hostname label is dropped; neither mode ever carries a base_url/IP
(the Cell has no such field), and `assert_no_leak` is a belt-and-braces guard."""
from __future__ import annotations

import json
import re
from pathlib import Path

from gauntlet import errors
from gauntlet.models import (
    BaselineGap, CaseResult, Cell, ContextDepth, InstructionDelta, Scorecard,
)
from gauntlet.pricing import DEFAULT_COMPARE, savings_summary

# IPv4 (with optional :port) or any URL scheme — a scorecard must contain neither.
_LEAK_RE = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b|[a-zA-Z][a-zA-Z0-9+.-]*://")


def aggregate_cell(
    model: str,
    target: str | None,
    box: str,
    context: int,
    capability: str,
    results: list[CaseResult],
    latency_p50_s: float | None = None,
    tokens_per_s: float | None = None,
    ttft_p50_s: float | None = None,
    prompt_tokens: int | None = None,
    completion_tokens: int | None = None,
    errors: int = 0,
) -> Cell:
    scored = [r.score for r in results if r.score is not None]
    quality = sum(scored) / len(scored) if scored else None
    pass_rate = (sum(1 for r in results if r.passed) / len(results)) if results else None
    return Cell(
        model=model, target=target, box=box, context=context, capability=capability,
        quality=quality, pass_rate=pass_rate, latency_p50_s=latency_p50_s,
        tokens_per_s=tokens_per_s, ttft_p50_s=ttft_p50_s,
        prompt_tokens=prompt_tokens, completion_tokens=completion_tokens,
        cases=len(results), errors=errors,
        quality_by_tier=quality_by_tier(results),
        quality_by_dimension=quality_by_dimension(results),
        quality_by_arm=quality_by_arm(results),
        failure_modes=failure_mode_counts(results),
        integrity=integrity_counts(results),
        instruction_deltas=compute_instruction_deltas(
            results, model=model, capability=capability,
        ),
    )


def integrity_counts(results: list[CaseResult]) -> dict[str, int] | None:
    """Count integrity violations by kind across a cell.

    `None` means clean. Anything else means the cell contains cases that were
    marked unscored because the candidate reached for the answers or the
    network — and that the surrounding numbers deserve scrutiny. Surfacing this
    is the difference between a scorecard that reports results and one that
    reports results it can vouch for.
    """
    counts: dict[str, int] = {}
    for r in results:
        for violation in r.integrity_violations or ():
            kind = violation.get("kind", "unknown")
            counts[kind] = counts.get(kind, 0) + 1
    return dict(sorted(counts.items())) or None


def quality_by_tier(results: list[CaseResult]) -> dict[str, float] | None:
    """Mean quality per difficulty tier.

    The *shape* of a tier profile carries more information than the mean: a
    model that clears T1-T2 and collapses at T3 is a different proposition from
    one scoring evenly across all four, and a single averaged number hides that
    completely. Unscored cases are excluded rather than counted as 0.
    """
    buckets: dict[str, list[float]] = {}
    for r in results:
        if r.tier and r.score is not None:
            buckets.setdefault(r.tier, []).append(r.score)
    if not buckets:
        return None
    return {tier: sum(v) / len(v) for tier, v in sorted(buckets.items())}


def quality_by_dimension(results: list[CaseResult]) -> dict[str, float] | None:
    """Mean quality per capability axis (bug-fix, multi-function, …).

    Where the tier profile says how hard a model can go, this says what it is
    good *at* — and that is the axis Baton actually routes on. A single
    code-gen number cannot distinguish a model that fixes bugs well but cannot
    hold a multi-file refactor from its exact opposite. Unscored cases are
    excluded rather than counted as 0.
    """
    buckets: dict[str, list[float]] = {}
    for r in results:
        if r.dimension and r.score is not None:
            buckets.setdefault(r.dimension, []).append(r.score)
    if not buckets:
        return None
    return {dim: sum(v) / len(v) for dim, v in sorted(buckets.items())}


def quality_by_arm(results: list[CaseResult]) -> dict[str, float] | None:
    """Mean quality per instruction wrapper. Unscored cases are excluded."""
    buckets: dict[str, list[float]] = {}
    for r in results:
        if r.score is not None:
            buckets.setdefault(r.arm, []).append(r.score)
    if not buckets:
        return None
    return {arm: sum(v) / len(v) for arm, v in sorted(buckets.items())}


# Confirmed in the v2 contract open-questions; used here so a scorecard can
# say "the extra instruction helped" vs "this model never learned the pattern"
# vs "the extra instruction hurt a model that was already fine."
_INSTRUCTION_FLOOR = 0.10
_INSTRUCTION_EPS = 0.05
_COMPARED_ARMS = ("prompt_scaffolded", "few_shot", "multi_turn")


def classify_instruction_read(
    baseline: float | None,
    arm: float | None,
    delta: float | None,
) -> str:
    if baseline is None or arm is None or delta is None:
        return "insufficient_pairs"
    if delta < -_INSTRUCTION_EPS:
        return "over_prescriptive"
    if baseline <= _INSTRUCTION_FLOOR and abs(delta) <= _INSTRUCTION_EPS:
        return "not_offload_candidate"
    if delta > _INSTRUCTION_EPS:
        return "scaffolding_recovers"
    if baseline >= 1.0 - _INSTRUCTION_EPS:
        return "flat_already_capable"
    if baseline > 0.5:
        return "flat_already_capable"
    return "not_offload_candidate"


def compute_instruction_deltas(
    results: list[CaseResult],
    *,
    model: str,
    capability: str,
) -> list[InstructionDelta]:
    """Pair raw vs each other arm, per task (`dimension`).

    Tasks with only one arm (every battery except prompt-lab) yield nothing,
    so ordinary cells stay empty. `quality` on the cell is untouched.
    """
    by_task_arm: dict[tuple[str, str], list[float]] = {}
    for r in results:
        if not r.dimension or r.score is None:
            continue
        by_task_arm.setdefault((r.dimension, r.arm), []).append(r.score)
    tasks = sorted({task for task, _arm in by_task_arm})
    out: list[InstructionDelta] = []
    for task in tasks:
        arms = {arm for (t, arm) in by_task_arm if t == task}
        if "raw" not in arms or len(arms) < 2:
            continue
        raw_scores = by_task_arm[(task, "raw")]
        baseline = sum(raw_scores) / len(raw_scores)
        for compared in _COMPARED_ARMS:
            if compared not in arms:
                continue
            other = by_task_arm[(task, compared)]
            arm_q = sum(other) / len(other)
            delta = arm_q - baseline
            out.append(InstructionDelta(
                model=model, capability=capability, task=task,
                baseline_arm="raw", compared_arm=compared,
                baseline_quality=baseline, arm_quality=arm_q, delta=delta,
                n_paired=min(len(raw_scores), len(other)),
                read=classify_instruction_read(baseline, arm_q, delta),
            ))
    return out


def failure_mode_counts(results: list[CaseResult]) -> dict[str, int] | None:
    """How many cases failed each way (`none` — i.e. clean passes — excluded).

    This is what lets Baton distinguish a capability gap from a working-memory
    problem: `no_code_emitted` and `syntax_error` say the model cannot engage
    with the task at all, while `wrong_answer` says it produced plausible code
    with a defect. Only the latter is a candidate for scaffolding
    (selective-offload principle, D-2026-06-30c).
    """
    counts: dict[str, int] = {}
    for r in results:
        mode = r.failure_mode
        if mode and mode != "none":
            counts[mode] = counts.get(mode, 0) + 1
    return dict(sorted(counts.items())) or None


def to_dict(scorecard: Scorecard, share: bool = False) -> dict:
    data = scorecard.model_dump()
    if share:
        for cell in data["cells"]:
            cell.pop("target", None)
    return data


def assert_no_leak(text: str) -> None:
    """Refuse to emit a scorecard that contains an IP address or URL."""
    match = _LEAK_RE.search(text)
    if match:
        raise errors.GauntletError(
            f"refusing to write scorecard: looks like a leaked endpoint ({match.group()!r})"
        )


def write_json(scorecard: Scorecard, path: str | Path, share: bool = False) -> None:
    payload = json.dumps(to_dict(scorecard, share=share), indent=2)
    assert_no_leak(payload)
    Path(path).write_text(payload, encoding="utf-8")


def _fmt(value: float | None, places: int = 2) -> str:
    return "—" if value is None else f"{value:.{places}f}"


def _render_theme_report(scorecard: Scorecard) -> list[str]:
    """Champions + per-theme breakdown. Skip when no cell maps to a named suite."""
    from gauntlet.themes import THEMES, theme_champions, theme_for_capability

    by_theme: dict[str, list] = {}
    for cell in scorecard.cells:
        tid = theme_for_capability(cell.capability)
        if tid:
            by_theme.setdefault(tid, []).append(cell)
    if not by_theme:
        return []

    requested = [t for t in (scorecard.run.themes or []) if t in by_theme]
    order = requested or [t for t in THEMES if t in by_theme]
    champs = {c.theme: c for c in theme_champions(scorecard.cells) if c.theme in order}
    if not champs and not order:
        return []

    lines = ["", "## Theme champions", ""]
    if scorecard.run.themes:
        lines.append(f"- **suites:** {', '.join(scorecard.run.themes)}")
        lines.append("")
    lines += [
        "| theme | champion | quality | cells |",
        "|---|---|---|---|",
    ]
    for tid in order:
        ch = champs.get(tid)
        title = THEMES[tid].title if tid in THEMES else tid
        if ch is None:
            lines.append(f"| {title} | — | — | 0 |")
        else:
            lines.append(
                f"| {title} | {ch.model} | {_fmt(ch.quality)} | {ch.n_cells} |"
            )
    for tid in order:
        spec = THEMES.get(tid)
        title = spec.title if spec else tid
        lines += ["", f"### {title}", ""]
        if spec:
            lines.append(spec.blurb)
            lines.append("")
        lines += [
            "| model | capability | quality | pass | tok/s | cases |",
            "|---|---|---|---|---|---|",
        ]
        for c in by_theme.get(tid, []):
            lines.append(
                "| "
                + " | ".join([
                    c.model, c.capability, _fmt(c.quality), _fmt(c.pass_rate),
                    _fmt(c.tokens_per_s, 0), str(c.cases),
                ])
                + " |"
            )
    return lines


def render_markdown(scorecard: Scorecard, share: bool = False,
                    compare: list[str] | None = None) -> str:
    run = scorecard.run
    lines = [
        "# Gauntlet scorecard",
        "",
        f"- **run:** {run.id}  **date:** {run.date}  **gauntlet:** {run.gauntlet_version}",
        "",
    ]
    header = ["model", "box", "ctx", "capability", "quality", "pass", "tok/s", "ttft", "cases", "err"]
    if not share:
        header.insert(2, "target")
    lines.append("| " + " | ".join(header) + " |")
    lines.append("|" + "|".join(["---"] * len(header)) + "|")
    for c in scorecard.cells:
        row = [c.model, c.box]
        if not share:
            row.append(c.target or "—")
        row += [
            str(c.context), c.capability, _fmt(c.quality), _fmt(c.pass_rate),
            _fmt(c.tokens_per_s, 0), _fmt(c.ttft_p50_s, 2), str(c.cases), str(c.errors),
        ]
        lines.append("| " + " | ".join(row) + " |")

    savings = savings_summary(scorecard.cells, compare=compare or DEFAULT_COMPARE)
    if savings:
        lines.append(savings)

    lines.extend(_render_theme_report(scorecard))

    delta_cells = [c for c in scorecard.cells if c.instruction_deltas]
    if delta_cells:
        lines += [
            "",
            "## Instruction styles",
            "",
            "Same task, three wrappers: raw / format-locked (`prompt_scaffolded`) / worked example (`few_shot`). "
            "Delta is compared minus raw. A negative delta means the extra instruction **hurt** "
            "(over-prescriptive prompts can degrade a model that already knew the pattern).",
            "",
            "| model | task | raw | compared | compared quality | delta | read |",
            "|---|---|---|---|---|---|---|",
        ]
        for c in delta_cells:
            for d in c.instruction_deltas:
                lines.append(
                    "| "
                    + " | ".join([
                        c.model, d.task, _fmt(d.baseline_quality),
                        d.compared_arm, _fmt(d.arm_quality),
                        _fmt(d.delta), d.read,
                    ])
                    + " |"
                )

    return "\n".join(lines) + "\n"


def write_markdown(scorecard: Scorecard, path: str | Path, share: bool = False) -> None:
    text = render_markdown(scorecard, share=share)
    assert_no_leak(text)
    Path(path).write_text(text, encoding="utf-8")


def merge_into_scorecard(
    path: str | Path,
    *,
    cells: list[Cell] | None = None,
    context_depth: list[ContextDepth] | None = None,
    baseline_gaps: list[BaselineGap] | None = None,
    share: bool = False,
) -> None:
    """Load an existing scorecard JSON, append the given sections, and rewrite it
    (through the same leak guard). Lets `depth`/`embed`/`baseline` enrich a prior run."""
    sc = Scorecard.model_validate_json(Path(path).read_text(encoding="utf-8"))
    if cells:
        sc.cells.extend(cells)
    if context_depth:
        sc.context_depth.extend(context_depth)
    if baseline_gaps:
        sc.baseline_gaps.extend(baseline_gaps)
    write_json(sc, path, share=share)
