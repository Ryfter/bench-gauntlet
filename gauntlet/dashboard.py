"""Browser dashboard for a scorecard. Self-contained HTML, no network.

Built so a run is readable as an inspection card — five axes, jobs as punched
slots, prompt-lab reads in color — instead of a wall of terminal tables.
"""
from __future__ import annotations

import html
from pathlib import Path

from gauntlet.models import Cell, Scorecard
from gauntlet.scorecard import (
    _fmt,
    assert_no_leak,
    glance_models,
)
from gauntlet.themes import THEMES, theme_champions, theme_for_capability


def _esc(value) -> str:
    return html.escape("" if value is None else str(value), quote=True)


def _tone(score: float | None) -> str:
    if score is None:
        return "mute"
    if score >= 0.85:
        return "good"
    if score >= 0.6:
        return "ok"
    return "bad"


def _pct(score: float | None) -> str:
    if score is None:
        return "—"
    return f"{score * 100:.0f}"


def _meter(label: str, score: float | None, caption: str) -> str:
    width = 0 if score is None else max(0, min(100, score * 100))
    return (
        f'<div class="meter">'
        f'<div class="meter-head"><span>{_esc(label)}</span>'
        f'<strong class="t-{_tone(score)}">{_esc(caption)}</strong></div>'
        f'<div class="track"><i style="width:{width:.1f}%"></i></div>'
        f"</div>"
    )


def _read_tone(read: str) -> str:
    return {
        "scaffolding_recovers": "good",
        "over_prescriptive": "bad",
        "not_offload_candidate": "mute",
        "flat_already_capable": "ok",
        "insufficient_pairs": "mute",
    }.get(read, "mute")


def _read_plain(read: str) -> str:
    return {
        "scaffolding_recovers": "extra instruction helped",
        "over_prescriptive": "extra instruction hurt",
        "not_offload_candidate": "wording will not teach this",
        "flat_already_capable": "already could do it",
        "insufficient_pairs": "not enough pairs",
    }.get(read, read.replace("_", " "))


def render_html(scorecard: Scorecard, share: bool = False) -> str:
    """Full HTML document. `share` drops hostname labels like the Markdown report."""
    sc = scorecard
    glances = glance_models(sc.cells)
    speeds = [g.tokens_per_s for g in glances if g.tokens_per_s]
    speed_cap = max(speeds) if speeds else 1.0

    themes_line = ", ".join(sc.run.themes) if sc.run.themes else "all"
    n_cases = sum(c.cases for c in sc.cells)
    n_err = sum(c.errors for c in sc.cells)

    model_blocks = []
    for g in glances:
        speed_frac = None if g.tokens_per_s is None else g.tokens_per_s / speed_cap
        model_blocks.append(
            f'<article class="plate">'
            f'<header><h2>{_esc(g.model)}</h2>'
            f'<p class="stamp">{g.n_cells} cells · {g.cases} cases</p></header>'
            f'{_meter("Quality", g.quality, _fmt(g.quality))}'
            f'{_meter("Finishes", g.pass_rate, _fmt(g.pass_rate))}'
            f'{_meter("Completeness", g.completeness, _fmt(g.completeness))}'
            f'{_meter("Speed", speed_frac, _fmt(g.tokens_per_s, 0) + " tok/s")}'
            f'<div class="errors t-{_tone(0.0 if g.errors else 1.0)}">'
            f'<span>Errors</span><strong>{g.errors}</strong>'
            f'<em>of {g.cases} — dead calls, not wrong answers</em></div>'
            f"</article>"
        )

    job_cards = []
    for cell in sc.cells:
        job_cards.append(
            f'<a class="job t-{_tone(cell.quality)}" href="#cell-{_esc(cell.capability)}">'
            f'<span class="job-name">{_esc(cell.capability)}</span>'
            f'<span class="job-model">{_esc(cell.model)}</span>'
            f'<span class="job-score">{_esc(_fmt(cell.quality))}</span>'
            f'<span class="job-meta">{cell.cases} cases · {_fmt(cell.tokens_per_s, 0)} tok/s · '
            f'{cell.errors} err</span>'
            f'<span class="job-bar"><i style="width:{0 if cell.quality is None else cell.quality*100:.1f}%"></i></span>'
            f"</a>"
        )

    champs = theme_champions(sc.cells)
    theme_rows = "".join(
        f"<tr><td>{_esc(c.title)}</td><td>{_esc(c.model)}</td>"
        f'<td class="t-{_tone(c.quality)}">{_fmt(c.quality)}</td>'
        f"<td>{c.n_cells}</td></tr>"
        for c in champs
    )
    theme_sections = []
    by_theme: dict[str, list[Cell]] = {}
    for cell in sc.cells:
        tid = theme_for_capability(cell.capability)
        if tid:
            by_theme.setdefault(tid, []).append(cell)
    for tid in THEMES:
        if tid not in by_theme:
            continue
        spec = THEMES[tid]
        rows = "".join(
            f"<tr><td>{_esc(c.model)}</td><td>{_esc(c.capability)}</td>"
            f'<td class="t-{_tone(c.quality)}">{_fmt(c.quality)}</td>'
            f"<td>{_fmt(c.pass_rate)}</td><td>{_fmt(c.tokens_per_s, 0)}</td>"
            f"<td>{c.cases}</td></tr>"
            for c in by_theme[tid]
        )
        theme_sections.append(
            f'<section class="block"><h3>{_esc(spec.title)}</h3>'
            f"<p class='lede'>{_esc(spec.blurb)}</p>"
            f"<table><thead><tr><th>model</th><th>job</th><th>quality</th>"
            f"<th>finishes</th><th>tok/s</th><th>cases</th></tr></thead>"
            f"<tbody>{rows}</tbody></table></section>"
        )

    delta_rows = []
    for cell in sc.cells:
        for d in cell.instruction_deltas:
            delta_rows.append(
                f"<tr><td>{_esc(cell.model)}</td><td>{_esc(d.task)}</td>"
                f"<td>{_fmt(d.baseline_quality)}</td><td>{_esc(d.compared_arm)}</td>"
                f"<td>{_fmt(d.arm_quality)}</td>"
                f'<td class="t-{_tone(None if d.delta is None else (0.5 + (d.delta or 0)/2))}">{_fmt(d.delta)}</td>'
                f'<td class="t-{_read_tone(d.read)}">{_esc(_read_plain(d.read))}</td></tr>'
            )
    prompts_block = ""
    if delta_rows:
        prompts_block = (
            '<section id="prompts" class="sheet">'
            "<h2>Instruction styles</h2>"
            "<p class='lede'>Same job, three ways of asking. "
            "A negative delta means the extra instruction hurt.</p>"
            "<table><thead><tr><th>model</th><th>task</th><th>raw</th>"
            "<th>wrapper</th><th>with wrapper</th><th>delta</th><th>read</th>"
            "</tr></thead><tbody>"
            + "".join(delta_rows)
            + "</tbody></table></section>"
        )

    target_col = "" if share else "<th>target</th>"
    detail_rows = []
    for cell in sc.cells:
        tgt = "" if share else f"<td>{_esc(cell.target or '—')}</td>"
        detail_rows.append(
            f'<tr id="cell-{_esc(cell.capability)}"><td>{_esc(cell.model)}</td>'
            f"<td>{_esc(cell.box)}</td>{tgt}<td>{cell.context}</td>"
            f"<td>{_esc(cell.capability)}</td>"
            f'<td class="t-{_tone(cell.quality)}">{_fmt(cell.quality)}</td>'
            f"<td>{_fmt(cell.pass_rate)}</td><td>{_fmt(cell.tokens_per_s, 0)}</td>"
            f"<td>{_fmt(cell.ttft_p50_s)}</td><td>{cell.cases}</td>"
            f"<td>{cell.errors}</td></tr>"
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Gauntlet · {_esc(sc.run.id)}</title>
<style>
:root {{
  --iron: #161310;
  --plate: #221e19;
  --brass: #d4b06a;
  --paper: #f0e6d2;
  --rust: #c44932;
  --moss: #3d7a5a;
  --ok: #c4a35a;
  --smoke: #9a9084;
  --line: rgba(212,176,106,0.22);
}}
* {{ box-sizing: border-box; }}
html, body {{ margin: 0; background: var(--iron); color: var(--paper); }}
body {{
  font-family: "Avenir Next", "Segoe UI", "Helvetica Neue", sans-serif;
  font-size: 16px;
  line-height: 1.45;
}}
h1, h2, h3 {{
  font-family: "Avenir Next Condensed", "Futura", "Arial Narrow", sans-serif;
  font-weight: 700;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  margin: 0;
}}
a {{ color: var(--brass); text-decoration: none; }}
.wrap {{ max-width: 1120px; margin: 0 auto; padding: 28px 22px 80px; }}
.mast {{
  display: flex; flex-wrap: wrap; justify-content: space-between;
  gap: 12px 24px; border-bottom: 1px solid var(--line); padding-bottom: 18px;
}}
.mast .mark {{
  font-family: "Avenir Next Condensed", "Futura", "Arial Narrow", sans-serif;
  letter-spacing: 0.28em; font-size: 13px; color: var(--brass);
}}
.mast h1 {{ font-size: 42px; letter-spacing: 0.12em; margin-top: 6px; }}
.mast .meta {{ color: var(--smoke); text-align: right; font-size: 14px; }}
.nav {{
  position: sticky; top: 0; z-index: 5;
  background: rgba(22,19,16,0.92); backdrop-filter: blur(8px);
  display: flex; gap: 8px; flex-wrap: wrap;
  padding: 10px 0; border-bottom: 1px solid var(--line); margin: 0 -22px 28px;
  padding-left: 22px; padding-right: 22px;
}}
.nav a {{
  border: 1px solid var(--line); padding: 6px 12px; font-size: 12px;
  letter-spacing: 0.14em; text-transform: uppercase; color: var(--paper);
}}
.nav a:hover, .nav a:focus {{ border-color: var(--brass); color: var(--brass); outline: none; }}
.legend {{
  display: grid; grid-template-columns: repeat(5, 1fr); gap: 10px;
  margin-bottom: 28px;
}}
.legend div {{
  border: 1px solid var(--line); padding: 12px 14px; background: var(--plate);
}}
.legend strong {{
  display: block; font-size: 11px; letter-spacing: 0.16em;
  text-transform: uppercase; color: var(--brass); margin-bottom: 4px;
}}
.legend span {{ color: var(--smoke); font-size: 13px; }}
.plates {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 16px; }}
.plate {{
  background: var(--plate); border: 1px solid var(--line); padding: 18px 18px 14px;
}}
.plate h2 {{ font-size: 22px; letter-spacing: 0.04em; text-transform: none; }}
.stamp {{ color: var(--smoke); font-size: 12px; margin: 4px 0 14px; letter-spacing: 0.08em; }}
.meter {{ margin: 10px 0; }}
.meter-head {{ display: flex; justify-content: space-between; font-size: 12px; letter-spacing: 0.12em; text-transform: uppercase; }}
.track {{ height: 8px; background: #2c2722; margin-top: 5px; }}
.track i {{ display: block; height: 100%; background: var(--brass); }}
.t-good {{ color: var(--moss); }}
.t-ok {{ color: var(--ok); }}
.t-bad {{ color: var(--rust); }}
.t-mute {{ color: var(--smoke); }}
.errors {{ margin-top: 14px; display: flex; gap: 10px; align-items: baseline; font-size: 13px; }}
.errors strong {{ font-size: 22px; font-variant-numeric: tabular-nums; }}
.errors em {{ color: var(--smoke); font-style: normal; }}
.jobs {{
  display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
  gap: 10px; margin-top: 12px;
}}
.job {{
  display: grid; grid-template-rows: auto auto auto 8px;
  gap: 4px; background: var(--plate); border: 1px solid var(--line);
  padding: 14px; color: inherit;
}}
.job:hover, .job:focus {{ border-color: var(--brass); outline: none; }}
.job-name {{ letter-spacing: 0.12em; text-transform: uppercase; font-size: 12px; color: var(--brass); }}
.job-model {{ font-size: 12px; color: var(--smoke); }}
.job-score {{ font-size: 28px; font-variant-numeric: tabular-nums; font-weight: 700; }}
.job-meta {{ font-size: 12px; color: var(--smoke); }}
.job-bar {{ display: block; height: 4px; background: #2c2722; }}
.job-bar i {{ display: block; height: 100%; background: currentColor; }}
.sheet {{ margin-top: 40px; }}
.sheet h2 {{ font-size: 18px; margin-bottom: 8px; }}
.lede {{ color: var(--smoke); margin: 0 0 14px; max-width: 62ch; }}
.block {{ margin: 22px 0; }}
.block h3 {{ font-size: 15px; margin-bottom: 6px; }}
table {{ width: 100%; border-collapse: collapse; font-size: 14px; }}
th, td {{ text-align: left; padding: 8px 10px; border-bottom: 1px solid var(--line); vertical-align: top; }}
th {{
  font-size: 11px; letter-spacing: 0.14em; text-transform: uppercase;
  color: var(--brass); font-weight: 600;
}}
.foot {{ margin-top: 40px; color: var(--smoke); font-size: 12px; }}
@media (max-width: 720px) {{
  .legend {{ grid-template-columns: 1fr 1fr; }}
  .mast h1 {{ font-size: 28px; }}
  .mast .meta {{ text-align: left; }}
}}
@media (prefers-reduced-motion: reduce) {{
  * {{ scroll-behavior: auto !important; }}
}}
</style>
</head>
<body>
<div class="wrap">
  <header class="mast">
    <div>
      <div class="mark">Gauntlet</div>
      <h1>{_esc(sc.run.id)}</h1>
    </div>
    <p class="meta">
      { _esc(sc.run.date) } · gauntlet { _esc(sc.run.gauntlet_version) }<br>
      suites: {_esc(themes_line)}<br>
      {n_cases} cases · {n_err} errors · {len(sc.cells)} cells
    </p>
  </header>
  <nav class="nav" aria-label="On this card">
    <a href="#glance">Glance</a>
    <a href="#jobs">Jobs</a>
    <a href="#themes">Themes</a>
    {"<a href='#prompts'>Prompts</a>" if delta_rows else ""}
    <a href="#table">Table</a>
  </nav>

  <section id="glance">
    <h2 class="sheet" style="margin-top:0">At a glance</h2>
    <p class="lede">How to read</p>
    <div class="legend">
      <div><strong>Quality</strong><span>Mean score on cases that scored. Missing is not zero.</span></div>
      <div><strong>Finishes</strong><span>Fraction of cases the model got right.</span></div>
      <div><strong>Completeness</strong><span>Fraction the endpoint actually answered.</span></div>
      <div><strong>Speed</strong><span>Tokens per second. First-token wait is in the table.</span></div>
      <div><strong>Errors</strong><span>Never got an answer. Not the same as a wrong answer.</span></div>
    </div>
    <div class="plates">
      {"".join(model_blocks) or "<p class='lede'>No cells in this run.</p>"}
    </div>
  </section>

  <section id="jobs" class="sheet">
    <h2>Jobs</h2>
    <p class="lede">Each tile is one model on one battery. Click through to the table row.</p>
    <div class="jobs">{"".join(job_cards)}</div>
  </section>

  <section id="themes" class="sheet">
    <h2>Themes</h2>
    <p class="lede">Champion is mean quality across that suite. Unscored cells are skipped.</p>
    {"<table><thead><tr><th>theme</th><th>champion</th><th>quality</th><th>cells</th></tr></thead><tbody>" + theme_rows + "</tbody></table>" if theme_rows else "<p class='lede'>No themed cells.</p>"}
    {"".join(theme_sections)}
  </section>

  {prompts_block}

  <section id="table" class="sheet">
    <h2>By cell</h2>
    <table>
      <thead><tr><th>model</th><th>box</th>{target_col}<th>ctx</th><th>job</th>
      <th>quality</th><th>finishes</th><th>tok/s</th><th>ttft</th><th>cases</th><th>err</th></tr></thead>
      <tbody>{"".join(detail_rows)}</tbody>
    </table>
  </section>
  <p class="foot">Local file. No network. A scorecard never carries an endpoint or IP.</p>
</div>
</body>
</html>
"""


def write_html(scorecard: Scorecard, path: str | Path, share: bool = False) -> None:
    text = render_html(scorecard, share=share)
    assert_no_leak(text)
    Path(path).write_text(text, encoding="utf-8")


def find_latest_scorecard(root: str | Path = "scorecards") -> Path | None:
    root = Path(root)
    if not root.exists():
        return None
    cands = [p for p in root.rglob("*.json") if p.is_file()]
    if not cands:
        return None
    cands.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return cands[0]
