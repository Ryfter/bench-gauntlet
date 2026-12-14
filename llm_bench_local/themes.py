"""Topic groups. A theme is a bundle of batteries plus a report heading.

How big a run is belongs to `llm_bench_local.suites` (quick / medium / full).

Pure — no HTTP. `llm-bench-local run --theme coding` filters the work matrix; the
scorecard groups cells and names a champion per theme.
"""
from __future__ import annotations

from pydantic import BaseModel

from llm_bench_local.battery import Battery


class ThemeSpec(BaseModel):
    id: str
    title: str
    blurb: str
    capabilities: tuple[str, ...] = ()


class ThemeChampion(BaseModel):
    theme: str
    title: str
    model: str
    quality: float
    n_cells: int


THEMES: dict[str, ThemeSpec] = {
    "all": ThemeSpec(
        id="all", title="All",
        blurb="Every battery in the directory.",
    ),
    "coding": ThemeSpec(
        id="coding", title="Coding",
        blurb="Write, fix, and rewrite Python.",
        capabilities=("code-gen", "code-debug", "code-transform"),
    ),
    "summarization": ThemeSpec(
        id="summarization", title="Summarization",
        blurb="Compress one source or merge several, without inventing facts.",
        capabilities=("summarize-short", "summarize-long", "synthesize"),
    ),
    "writing": ThemeSpec(
        id="writing", title="Writing",
        blurb="Produce text in a stated register: formal, personal, scientific.",
        capabilities=("write-formal", "write-personal", "write-scientific"),
    ),
    "structured": ThemeSpec(
        id="structured", title="Structured output",
        blurb="Labels, JSON, commit lines, OCR cleanup — form is the job.",
        capabilities=("classify", "extract-json", "commit-msg", "ocr-repair"),
    ),
    "reasoning": ThemeSpec(
        id="reasoning", title="Reasoning",
        blurb="Word problems with a single exact answer.",
        capabilities=("reasoning",),
    ),
    "judging": ThemeSpec(
        id="judging", title="Judging",
        blurb="Grade another model's output against a rubric.",
        capabilities=("judge",),
    ),
    "cooking": ThemeSpec(
        id="cooking", title="Cooking",
        blurb="Rewrite recipes: convert methods, scale, substitute, adapt for diet or altitude.",
        capabilities=("recipes",),
    ),
    "instruction": ThemeSpec(
        id="instruction", title="Instruction following",
        blurb="Same eight tasks, three prompt wrappers. The scorecard delta is the lesson.",
        capabilities=("prompt-lab",),
    ),
}

_ALIASES = {
    "code": "coding",
    "summarize": "summarization",
    "summary": "summarization",
    "write": "writing",
    "prompts": "instruction",
    "prompt": "instruction",
    "prompt-lab": "instruction",
    "format": "structured",
    "json": "structured",
    "ocr": "structured",
    "math": "reasoning",
    "recipes": "cooking",
    "recipe": "cooking",
    "kitchen": "cooking",
}

_CAP_TO_THEME: dict[str, str] = {}
for _spec in THEMES.values():
    if _spec.id in {"all"}:
        continue
    for _cap in _spec.capabilities:
        _CAP_TO_THEME[_cap] = _spec.id


def known_theme_ids() -> list[str]:
    return list(THEMES)


def resolve_themes(names: list[str] | None) -> list[str]:
    """Map CLI tokens to theme ids. Empty / all → `['all']`. Unknown → ValueError."""
    if not names:
        return ["all"]
    out: list[str] = []
    seen: set[str] = set()
    unknown: list[str] = []
    for raw in names:
        key = raw.strip().lower()
        key = _ALIASES.get(key, key)
        if key not in THEMES:
            unknown.append(raw)
            continue
        if key == "all":
            return ["all"]
        if key not in seen:
            seen.add(key)
            out.append(key)
    if unknown:
        known = ", ".join(known_theme_ids())
        raise ValueError(
            f"unknown theme {unknown[0]!r}. Choose from: {known}"
        )
    return out or ["all"]


def select_batteries(batteries: list[Battery], themes: list[str]) -> list[Battery]:
    """Keep batteries whose capability is in any requested theme. `all` keeps all."""
    if not themes or "all" in themes:
        return list(batteries)
    wanted: set[str] = set()
    for tid in themes:
        spec = THEMES[tid]
        wanted.update(spec.capabilities)
    return [b for b in batteries if b.capability in wanted]


def theme_for_capability(capability: str) -> str | None:
    return _CAP_TO_THEME.get(capability)


def theme_champions(cells) -> list[ThemeChampion]:
    """Best model per theme by mean scored quality. Unscored cells are skipped."""
    buckets: dict[tuple[str, str], list[float]] = {}
    for cell in cells:
        tid = theme_for_capability(cell.capability)
        if tid is None or cell.quality is None:
            continue
        buckets.setdefault((tid, cell.model), []).append(cell.quality)
    means: dict[str, ThemeChampion] = {}
    for (tid, model), scores in buckets.items():
        quality = sum(scores) / len(scores)
        current = means.get(tid)
        if current is None or quality > current.quality:
            means[tid] = ThemeChampion(
                theme=tid, title=THEMES[tid].title, model=model,
                quality=quality, n_cells=len(scores),
            )
    order = [t for t in THEMES if t not in {"all"}]
    return [means[t] for t in order if t in means]


def format_theme_list() -> str:
    lines = []
    for spec in THEMES.values():
        caps = ", ".join(spec.capabilities) if spec.capabilities else "(every battery in --batteries)"
        alias = [k for k, v in _ALIASES.items() if v == spec.id]
        extra = f"  aliases: {', '.join(alias)}" if alias else ""
        lines.append(f"{spec.id:16s} {spec.blurb}")
        lines.append(f"{'':16s} {caps}{extra}")
    return "\n".join(lines) + "\n"
