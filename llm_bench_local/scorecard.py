"""Aggregate CaseResults into a Cell, assemble a Scorecard, and emit it as
canonical JSON + a Markdown report. Private vs shared (`--share`) differ only in
whether the hostname label is dropped; neither mode ever carries a base_url/IP
(the Cell has no such field), and `assert_no_leak` is a belt-and-braces guard."""
from __future__ import annotations

import json
import re
from pathlib import Path

from pydantic import BaseModel

from llm_bench_local import errors, persist
from llm_bench_local.models import (
    BaselineGap,
    CaseResult,
    Cell,
    ContextDepth,
    InstructionDelta,
    Scorecard,
)
from llm_bench_local.pricing import DEFAULT_COMPARE, savings_summary

# Endpoint forms that must never cross a public/reporting boundary.
_LEAK_RE = re.compile(
    r"\b\d{1,3}(?:\.\d{1,3}){3}\b|"
    r"[a-zA-Z][a-zA-Z0-9+.-]*://|"
    r"(?<![0-9A-Fa-f:])(?:[0-9A-Fa-f]{0,4}:){2,}[0-9A-Fa-f]{0,4}(?![0-9A-Fa-f:])|"
    r"\b(?:[A-Za-z0-9-]+\.)*[A-Za-z0-9-]+:\d{2,5}\b"
)
_IDENTIFIER_FIELDS = frozenset({"id", "model", "judge", "box", "target"})
_BARE_HOST_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9.-]*\Z")
# A plain model id ("llama-3.2-1b") has the same shape as a hostname. It is kept
# only with positive evidence: a parameter-count segment, or a known family
# followed by a number. Anything else stays redacted.
_NETWORK_NAME_RE = re.compile(
    r"\.(?:local|lan|home|internal|intranet|arpa|net|com|org|io|dev)\.?\Z", re.IGNORECASE)
_MODEL_ID_RE = re.compile(
    r"(?:\A|[-_.])\d+(?:x\d+)?(?:\.\d+)?[bm](?=[-_.]|\Z)|"
    r"\A(?:llama|qwen|gemma|phi|mistral|mixtral|deepseek|gpt|claude|granite|"
    r"devstral|codestral|smollm|starcoder|codellama|dolphin)[-_.]?\d",
    re.IGNORECASE)


def _is_model_id(value: str) -> bool:
    return bool(_MODEL_ID_RE.search(value)) and not _NETWORK_NAME_RE.search(value)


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
    scored_results = [r for r in results if r.score is not None]
    scored = [r.score for r in scored_results if r.score is not None]
    quality = sum(scored) / len(scored) if scored else None
    pass_rate = (sum(1 for r in scored_results if r.passed) / len(scored_results)
                 if scored_results else None)
    scored_coverage = len(scored_results) / len(results) if results else None
    return Cell(
        model=model, target=target, box=box, context=context, capability=capability,
        quality=quality, pass_rate=pass_rate, scored_coverage=scored_coverage,
        latency_p50_s=latency_p50_s,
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
    good *at* — and that is the axis a router actually routes on. A single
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

    Cases that carry a `pair` id (the recipe battery's twin prompts) are
    compared pair by pair: only twins where both arms scored count, so the
    raw mean is never taken over cases the other arm did not see.
    """
    # (task, compared arm) -> (raw scores, compared scores)
    series: dict[tuple[str, str], tuple[list[float], list[float]]] = {}
    by_task_arm: dict[tuple[str, str], list[float]] = {}
    twins: dict[tuple[str, str], dict[str, float]] = {}
    for r in results:
        if not r.dimension or r.score is None:
            continue
        if r.pair:
            twins.setdefault((r.dimension, r.pair), {})[r.arm] = r.score
        else:
            by_task_arm.setdefault((r.dimension, r.arm), []).append(r.score)
    for (task, arm), scores in by_task_arm.items():
        if arm in _COMPARED_ARMS and (task, "raw") in by_task_arm:
            series[(task, arm)] = (by_task_arm[(task, "raw")], scores)
    for (task, _pair), arms in sorted(twins.items()):
        if "raw" not in arms:
            continue
        for compared in _COMPARED_ARMS:
            if compared in arms:
                raw_list, other_list = series.setdefault((task, compared), ([], []))
                raw_list.append(arms["raw"])
                other_list.append(arms[compared])
    out: list[InstructionDelta] = []
    for task in sorted({task for task, _arm in series}):
        for compared in _COMPARED_ARMS:
            if (task, compared) not in series:
                continue
            raw_scores, other = series[(task, compared)]
            baseline = sum(raw_scores) / len(raw_scores)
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

    This is what lets a router distinguish a capability gap from a working-memory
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
        data = _sanitize_shared(data)
    return data


def _sanitize_shared(value, *, key: str | None = None):
    if isinstance(value, dict):
        return {k: _sanitize_shared(v, key=k) for k, v in value.items()}
    if isinstance(value, list):
        return [_sanitize_shared(v, key=key) for v in value]
    if isinstance(value, str):
        identifier = key in _IDENTIFIER_FIELDS or (key or "").endswith("_model")
        model_field = key in ("model", "judge") or (key or "").endswith("_model")
        bare_host = (identifier and _BARE_HOST_RE.fullmatch(value)
                     and not (model_field and _is_model_id(value)))
        if _LEAK_RE.search(value) or bare_host:
            return "<redacted>"
    return value


def assert_no_leak(text: str) -> None:
    """Refuse to emit a scorecard that contains an IP address or URL."""
    match = _LEAK_RE.search(text)
    if match:
        raise errors.LLMBenchError(
            "refusing to write scorecard: a private endpoint pattern was detected"
        )


def write_json(scorecard: Scorecard, path: str | Path, share: bool = False) -> None:
    payload = json.dumps(to_dict(scorecard, share=share), indent=2)
    assert_no_leak(payload)
    persist.atomic_write_text(path, payload)


def _fmt(value: float | None, places: int = 2) -> str:
    return "—" if value is None else f"{value:.{places}f}"


# Below this share of cases scored, a quality number rests on too few answers to
# trust without a second look (cut-off replies, load errors, no judge).
COVERAGE_WARN = 0.8


def scored_count(cell: Cell) -> int | None:
    """How many of the cell's cases got a score, or None when coverage is unknown."""
    if cell.scored_coverage is None:
        return None
    return round(cell.scored_coverage * cell.cases)


def _quality_text(quality: float | None, coverage: float | None, cases: int) -> str:
    if coverage is None:
        return _fmt(quality)
    text = f"{_fmt(quality)} ({round(coverage * cases)} of {cases} scored)"
    return text + " ⚠" if coverage < COVERAGE_WARN else text


def quality_with_coverage(cell: Cell) -> str:
    """`0.81 (24 of 70 scored)`, marked with a warning sign below `COVERAGE_WARN`."""
    return _quality_text(cell.quality, cell.scored_coverage, cell.cases)


def low_coverage_cells(cells: list[Cell]) -> list[Cell]:
    return [c for c in cells
            if c.scored_coverage is not None and c.scored_coverage < COVERAGE_WARN]


class ModelGlance(BaseModel):
    """One model's roll-up across every cell in the run."""
    model: str
    quality: float | None
    pass_rate: float | None      # finishes correctly
    completeness: float | None   # produced a result (not a dead call)
    tokens_per_s: float | None
    ttft_p50_s: float | None
    cases: int
    errors: int
    n_cells: int


def glance_models(cells: list[Cell]) -> list[ModelGlance]:
    """Case-weighted means. Null quality is excluded, never treated as 0."""
    groups: dict[str, list[Cell]] = {}
    for cell in cells:
        groups.setdefault(cell.model, []).append(cell)
    out: list[ModelGlance] = []
    for model, group in groups.items():
        cases = sum(c.cases for c in group)
        errors = sum(c.errors for c in group)
        q_w = [(c.quality, c.cases) for c in group if c.quality is not None and c.cases]
        p_w = [(c.pass_rate, c.cases) for c in group if c.pass_rate is not None and c.cases]
        s_w = [(c.tokens_per_s, c.cases) for c in group if c.tokens_per_s is not None and c.cases]
        t_w = [(c.ttft_p50_s, c.cases) for c in group if c.ttft_p50_s is not None and c.cases]

        def _wmean(pairs: list[tuple[float, int]]) -> float | None:
            if not pairs:
                return None
            num = sum(v * n for v, n in pairs)
            den = sum(n for _, n in pairs)
            return num / den if den else None

        out.append(ModelGlance(
            model=model,
            quality=_wmean(q_w),
            pass_rate=_wmean(p_w),
            completeness=(None if not cases else (cases - errors) / cases),
            tokens_per_s=_wmean(s_w),
            ttft_p50_s=_wmean(t_w),
            cases=cases, errors=errors, n_cells=len(group),
        ))
    out.sort(key=lambda g: (-1 if g.quality is None else -g.quality, g.model))
    return out


def _bar(fraction: float | None, width: int = 10) -> str:
    if fraction is None:
        return "—"
    filled = round(max(0.0, min(1.0, fraction)) * width)
    return "█" * filled + "░" * (width - filled)


def _render_glance(cells: list[Cell]) -> list[str]:
    cards = glance_models(cells)
    if not cards:
        return []
    speeds = [g.tokens_per_s for g in cards if g.tokens_per_s]
    speed_cap = max(speeds) if speeds else 1.0
    lines = [
        "",
        "## At a glance",
        "",
        "**How to read**",
        "",
        "- **Quality** — mean score on cases that actually scored. A missing score is *not* a zero.",
        "- **Finishes** — fraction of cases the model got right (pass rate).",
        "- **Completeness** — fraction of cases that produced a result (the endpoint answered).",
        "- **Speed** — tokens per second. First-token wait is in the detail table.",
        "- **Errors** — cases that never got an answer (dead target, crash). Not the same as a wrong answer.",
        "",
    ]
    for g in cards:
        speed_frac = None if g.tokens_per_s is None or not speed_cap else g.tokens_per_s / speed_cap
        lines += [
            f"### {g.model}",
            "",
            f"- Quality      `{_bar(g.quality)}`  {_fmt(g.quality)}",
            f"- Finishes     `{_bar(g.pass_rate)}`  {_fmt(g.pass_rate)}",
            f"- Completeness `{_bar(g.completeness)}`  {_fmt(g.completeness)}",
            f"- Speed        `{_bar(speed_frac)}`  {_fmt(g.tokens_per_s, 0)} tok/s",
            f"- Errors       {g.errors} of {g.cases} cases ({g.n_cells} cells)",
            "",
        ]
    # Rankings only mean something with two or more models that have a number.
    def _best(attr: str, *, higher: bool = True, fmt_places: int = 2):
        ranked = [g for g in cards if getattr(g, attr) is not None]
        if len(ranked) < 2:
            return None
        ranked.sort(key=lambda g: getattr(g, attr), reverse=higher)
        winner = ranked[0]
        return winner.model, _fmt(getattr(winner, attr), fmt_places)

    rows = [
        ("highest quality", _best("quality")),
        ("best finisher", _best("pass_rate")),
        ("most complete", _best("completeness")),
        ("fastest", _best("tokens_per_s", fmt_places=0)),
        ("fewest errors", _best("errors", higher=False, fmt_places=0)),
    ]
    if any(v is not None for _, v in rows):
        lines += ["**Rankings**", "", "| axis | winner | value |", "|---|---|---|"]
        for label, pair in rows:
            if pair is None:
                continue
            lines.append(f"| {label} | {pair[0]} | {pair[1]} |")
        lines.append("")
    return lines


def _render_theme_report(scorecard: Scorecard) -> list[str]:
    """Champions + per-theme breakdown. Skip when no cell maps to a named suite."""
    from llm_bench_local.themes import THEMES, theme_champions, theme_for_capability

    by_theme: dict[str, list] = {}
    for cell in scorecard.cells:
        tid = theme_for_capability(cell.capability)
        if tid:
            by_theme.setdefault(tid, []).append(cell)
    if not by_theme:
        return []

    # Show every concrete theme that has cells; `all` is not a heading.
    order = [t for t in THEMES if t in by_theme]
    champs = {c.theme: c for c in theme_champions(scorecard.cells) if c.theme in order}
    if not champs and not order:
        return []

    lines = ["", "## Theme champions", ""]
    if scorecard.run.themes:
        lines.append(f"- **themes:** {', '.join(scorecard.run.themes)}")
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
                    c.model, c.capability, quality_with_coverage(c), _fmt(c.pass_rate),
                    _fmt(c.tokens_per_s, 0), str(c.cases),
                ])
                + " |"
            )
    return lines


def _with_numbered_redactions(scorecard: Scorecard) -> Scorecard:
    """A copy for roll-ups in shared reports: each private model name becomes its
    own `<redacted N>`, so two private models are never averaged together."""
    aliases: dict[str, str] = {}
    cells = []
    for cell in scorecard.cells:
        name = cell.model
        if _sanitize_shared(name, key="model") != name:
            name = aliases.setdefault(name, f"<redacted {len(aliases) + 1}>")
        deltas = [d.model_copy(update={"model": name}) for d in cell.instruction_deltas]
        cells.append(cell.model_copy(update={"model": name, "instruction_deltas": deltas}))
    return scorecard.model_copy(update={"cells": cells})


def render_markdown(scorecard: Scorecard, share: bool = False,
                    compare: list[str] | None = None) -> str:
    safe = to_dict(scorecard, share=share) if share else scorecard.model_dump()
    run = safe["run"]
    lines = [
        "# llm-bench-local scorecard",
        "",
        f"- **run:** {run['id']}  **date:** {run['date']}  **llm-bench-local:** {run['gauntlet_version']}",
        f"- **suite:** {run.get('suite', 'full')}",
        "",
    ]
    view = _with_numbered_redactions(scorecard) if share else scorecard
    lines.extend(_render_glance(view.cells))
    lines += ["", "## By cell", ""]
    header = ["model", "box", "ctx", "capability", "quality", "pass", "tok/s", "ttft", "cases", "err"]
    if not share:
        header.insert(2, "target")
    lines.append("| " + " | ".join(header) + " |")
    lines.append("|" + "|".join(["---"] * len(header)) + "|")
    for c in safe["cells"]:
        row = [c["model"], c["box"]]
        if not share:
            row.append(c.get("target") or "—")
        row += [
            str(c["context"]), c["capability"],
            _quality_text(c["quality"], c.get("scored_coverage"), c["cases"]),
            _fmt(c["pass_rate"]),
            _fmt(c["tokens_per_s"], 0), _fmt(c["ttft_p50_s"], 2), str(c["cases"]), str(c["errors"]),
        ]
        lines.append("| " + " | ".join(row) + " |")

    savings = savings_summary(scorecard.cells, compare=compare or DEFAULT_COMPARE)
    if savings:
        lines.append(savings)

    lines.extend(_render_theme_report(view))

    delta_cells = [c for c in view.cells if c.instruction_deltas]
    if delta_cells:
        lines += [
            "",
            "## Instruction styles",
            "",
            ("Same task, three wrappers: raw / format-locked (`prompt_scaffolded`) / worked example (`few_shot`). "
            "Delta is compared minus raw. A negative delta means the extra instruction **hurt** "
            "(over-prescriptive prompts can degrade a model that already knew the pattern)."),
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
    persist.atomic_write_text(path, text)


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
