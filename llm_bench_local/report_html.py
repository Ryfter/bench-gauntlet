"""Offline interactive HTML scorecard report (no CDN — safe to open via file://)."""
from __future__ import annotations

import html
import json
from pathlib import Path

from llm_bench_local import persist
from llm_bench_local.champions import champions_by_capability
from llm_bench_local.models import Cell, Scorecard
from llm_bench_local.pricing import (
    DEFAULT_COMPARE,
    DEFAULT_FRONTIER_CALC,
    DEFAULT_GPU_WATTS,
    DEFAULT_MONTHLY_INPUT_M,
    DEFAULT_MONTHLY_OUTPUT_M,
    DEFAULT_SYSTEM_WATTS,
    DEFAULT_USD_PER_KWH,
    FRONTIER_DISPLAY,
    FRONTIER_PRICING,
)
from llm_bench_local.scorecard import (
    _fmt,
    assert_no_leak,
    quality_with_coverage,
    to_dict,
)


def _cell_row_payload(c: Cell, share: bool) -> dict:
    row = {
        "model": c.model,
        "box": c.box,
        "context": c.context,
        "capability": c.capability,
        "quality": c.quality,
        "pass_rate": c.pass_rate,
        "latency_p50_s": c.latency_p50_s,
        "tokens_per_s": c.tokens_per_s,
        "ttft_p50_s": c.ttft_p50_s,
        "prompt_tokens": c.prompt_tokens,
        "completion_tokens": c.completion_tokens,
        "cases": c.cases,
        "errors": c.errors,
    }
    if not share:
        row["target"] = c.target
    return row


def render_html(
    scorecard: Scorecard,
    share: bool = False,
    compare: list[str] | None = None,
) -> str:
    # `baseline --into` appends the frontier model's cell; it is not local hardware.
    # Filtered before redaction, which would rewrite the "frontier" label.
    scorecard = scorecard.model_copy(
        update={"cells": [c for c in scorecard.cells if c.box != "frontier"]})
    if share:
        # Same redaction as the shared JSON: hostnames can hide in box/model too.
        scorecard = Scorecard.model_validate(
            {**(safe := to_dict(scorecard, share=True)),
             "cells": [{**c, "target": None} for c in safe["cells"]]})
    run = scorecard.run
    compare_ids = compare or DEFAULT_COMPARE
    default_frontier = next(
        (f for f in compare_ids if f in FRONTIER_PRICING), DEFAULT_FRONTIER_CALC)
    champions = champions_by_capability(scorecard.cells)
    cells_payload = [_cell_row_payload(c, share) for c in scorecard.cells]
    champs_payload = [_cell_row_payload(c, share) for c in champions]

    pricing_js = {
        fid: {
            "name": FRONTIER_DISPLAY.get(fid, fid),
            "input_per_m": FRONTIER_PRICING[fid]["input_per_m"],
            "output_per_m": FRONTIER_PRICING[fid]["output_per_m"],
        }
        for fid in FRONTIER_PRICING
    }

    embed = {
        "share": share,
        "compare": compare_ids,
        "default_frontier": default_frontier,
        "defaults": {
            "monthly_input_m": DEFAULT_MONTHLY_INPUT_M,
            "monthly_output_m": DEFAULT_MONTHLY_OUTPUT_M,
            "system_watts": DEFAULT_SYSTEM_WATTS,
            "gpu_watts": DEFAULT_GPU_WATTS,
            "usd_per_kwh": DEFAULT_USD_PER_KWH,
            "frontier": default_frontier,
            "input_per_m": FRONTIER_PRICING[default_frontier]["input_per_m"],
            "output_per_m": FRONTIER_PRICING[default_frontier]["output_per_m"],
        },
        "pricing": pricing_js,
        "champions": champs_payload,
        "cells": cells_payload,
    }
    # Prevent accidental </script> termination in embedded JSON.
    embed_json = json.dumps(embed, ensure_ascii=False).replace("<", "\\u003c")

    show_target = not share

    def tr_cell(c: Cell) -> str:
        cols = [
            html.escape(c.model),
            html.escape(c.box),
        ]
        if show_target:
            cols.append(html.escape(c.target or "—"))
        cols += [
            str(c.context),
            html.escape(c.capability),
            html.escape(quality_with_coverage(c)),
            _fmt(c.pass_rate),
            _fmt(c.latency_p50_s, 2),
            _fmt(c.tokens_per_s, 0),
            _fmt(c.ttft_p50_s, 2),
            str(c.cases),
            str(c.errors),
        ]
        return "<tr>" + "".join(f"<td>{x}</td>" for x in cols) + "</tr>"

    champ_rows = ""
    for c in champions:
        label = f"{c.model} @ {c.context:,}"
        champ_rows += (
            "<tr>"
            f"<td>{html.escape(c.capability)}</td>"
            f"<td>{html.escape(label)}</td>"
            f"<td>{html.escape(c.box)}</td>"
            f"<td>{html.escape(quality_with_coverage(c))}</td>"
            f"<td>{_fmt(c.pass_rate)}</td>"
            f"<td>{_fmt(c.latency_p50_s, 2)}</td>"
            f"<td>{_fmt(c.tokens_per_s, 0)}</td>"
            f"<td>{_fmt(c.ttft_p50_s, 2)}</td>"
            "</tr>\n"
        )

    header = ["model", "box"]
    if show_target:
        header.append("target")
    header += ["ctx", "capability", "quality", "pass", "lat p50", "tok/s", "ttft", "cases", "err"]

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>llm-bench-local scorecard — {html.escape(run.id)}</title>
<style>
  :root {{
    --bg: #0f1419;
    --panel: #1a2332;
    --text: #e7ecf3;
    --muted: #9aa8bc;
    --accent: #5eb1ff;
    --border: #2d3a4f;
    --good: #6dd58c;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    font-family: ui-sans-serif, system-ui, -apple-system, Segoe UI, Roboto, Helvetica, Arial, sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.45;
    padding: 1.25rem 1.5rem 3rem;
  }}
  h1 {{ font-size: 1.5rem; margin: 0 0 0.25rem; }}
  h2 {{ font-size: 1.15rem; margin: 2rem 0 0.75rem; border-bottom: 1px solid var(--border); padding-bottom: 0.35rem; }}
  .meta {{ color: var(--muted); font-size: 0.9rem; margin-bottom: 1.5rem; }}
  .panel {{
    background: var(--panel);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 1rem 1.1rem;
    overflow-x: auto;
  }}
  table {{
    width: 100%;
    border-collapse: collapse;
    font-size: 0.88rem;
  }}
  th, td {{
    text-align: left;
    padding: 0.45rem 0.55rem;
    border-bottom: 1px solid var(--border);
    white-space: nowrap;
  }}
  th {{ color: var(--muted); font-weight: 600; }}
  tr:last-child td {{ border-bottom: none; }}
  .calc-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(11rem, 1fr));
    gap: 0.75rem 1rem;
    margin-bottom: 1rem;
  }}
  label {{
    display: flex;
    flex-direction: column;
    font-size: 0.8rem;
    color: var(--muted);
    gap: 0.25rem;
  }}
  input, select {{
    background: var(--bg);
    border: 1px solid var(--border);
    color: var(--text);
    border-radius: 6px;
    padding: 0.4rem 0.5rem;
    font-size: 0.9rem;
  }}
  .hint {{ font-size: 0.8rem; color: var(--muted); margin: 0.5rem 0 1rem; }}
  .savings {{ color: var(--good); font-weight: 600; }}
  footer {{ margin-top: 2.5rem; font-size: 0.78rem; color: var(--muted); }}
</style>
</head>
<body>
<h1>llm-bench-local scorecard</h1>
<p class="meta">run <strong>{html.escape(run.id)}</strong> · {html.escape(run.date)} · llm-bench-local {html.escape(run.gauntlet_version)}</p>

<h2>My local stack — hardware winners</h2>
<p class="hint">Best measured <code>model @ context</code> per capability on your hardware (by quality).</p>
<div class="panel">
<table>
  <thead>
    <tr>
      <th>capability</th><th>champion</th><th>hardware</th>
      <th>quality</th><th>pass</th><th>lat p50 (s)</th><th>tok/s</th><th>ttft (s)</th>
    </tr>
  </thead>
  <tbody>
{champ_rows or '<tr><td colspan="8">(no scored cells)</td></tr>'}
  </tbody>
</table>
</div>

<h2>Monthly local vs cloud cost calculator</h2>
<p class="hint">Reference assumptions only — not live API quotes. Token totals are allocated across profiles proportional to this run's measured usage. Rows with no measured tok/s are left out of the totals.</p>
<div class="panel">
  <div class="calc-grid" id="calc-inputs">
    <label>Monthly input tokens (millions)
      <input type="number" id="in-m" step="0.1" min="0" value="{DEFAULT_MONTHLY_INPUT_M}"/>
    </label>
    <label>Monthly output tokens (millions)
      <input type="number" id="out-m" step="0.1" min="0" value="{DEFAULT_MONTHLY_OUTPUT_M}"/>
    </label>
    <label>Cloud frontier tier
      <select id="frontier-select"></select>
    </label>
    <label>Cloud input $/1M tokens
      <input type="number" id="in-price" step="0.01" min="0"/>
    </label>
    <label>Cloud output $/1M tokens
      <input type="number" id="out-price" step="0.01" min="0"/>
    </label>
    <label>System watts (idle + CPU)
      <input type="number" id="sys-w" step="1" min="0" value="{DEFAULT_SYSTEM_WATTS:.0f}"/>
    </label>
    <label>GPU watts (inference)
      <input type="number" id="gpu-w" step="1" min="0" value="{DEFAULT_GPU_WATTS:.0f}"/>
    </label>
    <label>Electricity $/kWh
      <input type="number" id="kwh" step="0.01" min="0" value="{DEFAULT_USD_PER_KWH}"/>
    </label>
  </div>
  <table id="calc-table">
    <thead>
      <tr>
        <th>model @ ctx</th><th>hardware</th><th>capability</th>
        <th>tok/s</th><th>est. runtime (h/mo)</th><th>local power $/mo</th>
        <th>cloud API $/mo</th><th>monthly savings</th><th>annual savings</th>
      </tr>
    </thead>
    <tbody></tbody>
    <tfoot>
      <tr>
        <td colspan="4"><strong>Total</strong></td>
        <td id="tot-runtime">—</td>
        <td id="tot-local">—</td>
        <td id="tot-cloud">—</td>
        <td id="tot-month" class="savings">—</td>
        <td id="tot-year" class="savings">—</td>
      </tr>
    </tfoot>
  </table>
</div>

<h2>All cells</h2>
<div class="panel">
<table>
  <thead><tr>{"".join(f"<th>{html.escape(h)}</th>" for h in header)}</tr></thead>
  <tbody>
{"".join(tr_cell(c) for c in scorecard.cells) or '<tr><td colspan="' + str(len(header)) + '">(empty)</td></tr>'}
  </tbody>
</table>
</div>

<footer>
  Offline report — no external network. Local inference has no per-token fee; cloud and power figures are editable estimates.
</footer>

<script type="application/json" id="bench-data">{embed_json}</script>
<script>
(function () {{
  const DATA = JSON.parse(document.getElementById('bench-data').textContent);
  const cells = DATA.cells || [];
  const pricing = DATA.pricing || {{}};
  const frontierSel = document.getElementById('frontier-select');
  const inPrice = document.getElementById('in-price');
  const outPrice = document.getElementById('out-price');

  function fmt(n, d) {{
    if (n === null || n === undefined || Number.isNaN(n)) return '—';
    return Number(n).toFixed(d);
  }}
  function money(n) {{
    if (n === null || n === undefined || Number.isNaN(n)) return '—';
    return '$' + Number(n).toFixed(2);
  }}

  function allocShares() {{
    const weights = cells.map(c => {{
      const p = c.prompt_tokens || 0, o = c.completion_tokens || 0;
      let w = p + o;
      if (w <= 0) w = c.cases || 0;
      return w;
    }});
    const total = weights.reduce((a, b) => a + b, 0);
    if (total <= 0) return cells.map(() => 1 / Math.max(cells.length, 1));
    return weights.map(w => w / total);
  }}

  function fillFrontierSelect() {{
    frontierSel.innerHTML = '';
    const order = DATA.compare && DATA.compare.length ? DATA.compare : [DATA.default_frontier];
    const seen = new Set();
    for (const id of order) {{
      if (!pricing[id] || seen.has(id)) continue;
      seen.add(id);
      const opt = document.createElement('option');
      opt.value = id;
      opt.textContent = pricing[id].name || id;
      frontierSel.appendChild(opt);
    }}
    for (const id of Object.keys(pricing)) {{
      if (seen.has(id)) continue;
      const opt = document.createElement('option');
      opt.value = id;
      opt.textContent = pricing[id].name || id;
      frontierSel.appendChild(opt);
    }}
    frontierSel.value = DATA.defaults.frontier;
    syncFrontierPrices();
  }}

  function syncFrontierPrices() {{
    const p = pricing[frontierSel.value];
    if (p) {{
      inPrice.value = p.input_per_m;
      outPrice.value = p.output_per_m;
    }}
  }}

  function recalc() {{
    const inM = parseFloat(document.getElementById('in-m').value) || 0;
    const outM = parseFloat(document.getElementById('out-m').value) || 0;
    const inTok = Math.round(inM * 1e6);
    const outTok = Math.round(outM * 1e6);
    const inPerM = parseFloat(inPrice.value) || 0;
    const outPerM = parseFloat(outPrice.value) || 0;
    const watts = (parseFloat(document.getElementById('sys-w').value) || 0)
      + (parseFloat(document.getElementById('gpu-w').value) || 0);
    const kwh = parseFloat(document.getElementById('kwh').value) || 0;
    const shares = allocShares();
    const tbody = document.querySelector('#calc-table tbody');
    tbody.innerHTML = '';
    let totRuntime = 0, totLocal = 0, totCloud = 0;
    cells.forEach((c, i) => {{
      const pTok = Math.round(inTok * shares[i]);
      const oTok = Math.round(outTok * shares[i]);
      let runtime = null;
      if (c.tokens_per_s && c.tokens_per_s > 0) {{
        runtime = oTok / c.tokens_per_s / 3600;
        totRuntime += runtime;
      }}
      const localCost = runtime !== null ? runtime * (watts / 1000) * kwh : null;
      const cloudCost = (pTok / 1e6) * inPerM + (oTok / 1e6) * outPerM;
      // Without a measured tok/s there is no local cost, so no savings claim.
      let monthlySave = null;
      if (localCost !== null) {{
        totLocal += localCost;
        totCloud += cloudCost;
        monthlySave = cloudCost - localCost;
      }}
      const tr = document.createElement('tr');
      [
        c.model + ' @ ' + c.context.toLocaleString(),
        c.box || '',
        c.capability || '',
        fmt(c.tokens_per_s, 0),
        runtime !== null ? fmt(runtime, 1) : '—',
        money(localCost),
        money(cloudCost),
        money(monthlySave),
        money(monthlySave === null ? null : monthlySave * 12),
      ].forEach((text, col) => {{
        const td = document.createElement('td');
        td.textContent = text;
        if (col >= 7) td.className = 'savings';
        tr.appendChild(td);
      }});
      tbody.appendChild(tr);
    }});
    const totMonth = totCloud - totLocal;
    document.getElementById('tot-runtime').textContent = fmt(totRuntime, 1);
    document.getElementById('tot-local').textContent = money(totLocal);
    document.getElementById('tot-cloud').textContent = money(totCloud);
    document.getElementById('tot-month').textContent = money(totMonth);
    document.getElementById('tot-year').textContent = money(totMonth * 12);
  }}

  document.querySelectorAll('#calc-inputs input, #calc-inputs select').forEach(el => {{
    el.addEventListener('input', recalc);
    el.addEventListener('change', recalc);
  }});
  frontierSel.addEventListener('change', () => {{ syncFrontierPrices(); recalc(); }});
  fillFrontierSelect();
  recalc();
}})();
</script>
</body>
</html>
"""


def write_html(scorecard: Scorecard, path: str | Path, share: bool = False,
               compare: list[str] | None = None) -> None:
    text = render_html(scorecard, share=share, compare=compare)
    assert_no_leak(text)
    persist.atomic_write_text(path, text)
