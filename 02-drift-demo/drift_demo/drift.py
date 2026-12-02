"""Semantic drift demo: three teams, four questions, one Ossie definition.

    uv run lab-drift                 # print the comparison
    uv run lab-drift --html report.html

Each team's number comes from its own hand-written SQL. The official number comes
from the Ossie model through the compiler, so nobody re-implements the logic.
"""

from __future__ import annotations

import argparse
import html
import json
from pathlib import Path

from drift_demo.scenarios import SCENARIOS, Scenario
from lab.engine import Engine

HERE = Path(__file__).resolve().parent.parent
DEFAULT_HTML = HERE / "report.html"


def fmt(v: float | None, unit: str) -> str:
    if v is None:
        return "n/a"
    if unit == "usd":
        return f"${v:,.0f}"
    if unit == "pct":
        return f"{v * 100:.1f}%"
    return f"{v:,.0f}"


def spread_text(pct: float | None) -> str:
    if pct is None:
        return "not comparable"
    ratio = 1 + pct / 100
    return f"the highest is {ratio:.1f}x the lowest" if ratio >= 2 else f"{pct:.0f}% apart"


def run(engine: Engine) -> list[dict]:
    results = []
    for sc in SCENARIOS:
        official = engine.query([sc.metric], filters=sc.filters)
        off_val = official["rows"][0][0]
        teams = []
        for t in sc.teams:
            v = engine.con.execute(t.sql).fetchone()[0]
            v = float(v) if v is not None else None
            teams.append({"team": t.team, "label": t.label, "value": v, "sql": t.sql, "drift": t.drift,
                          "delta_pct": (v / off_val - 1) * 100 if v is not None and off_val else None})
        vals = [x["value"] for x in teams if x["value"] is not None] + [off_val]
        results.append({
            "key": sc.key, "question": sc.question, "unit": sc.unit, "metric": sc.metric,
            "filters": sc.filters, "official": off_val, "official_sql": official["sql"],
            "official_description": engine.model.metric(sc.metric).describe()["description"],
            "teams": teams, "spread_pct": (max(vals) / min(vals) - 1) * 100 if min(vals) else None,
        })
    return results


def print_report(results: list[dict]) -> None:
    for r in results:
        print(f"\n{r['question']}")
        print("-" * len(r["question"]))
        for t in r["teams"]:
            d = t["delta_pct"]
            print(f"  {t['team']:<18} {fmt(t['value'], r['unit']):>14}   "
                  f"{'' if d is None else f'{d:+.0f}% vs official':<18}  {t['drift']}")
        print(f"  {'Ossie (official)':<18} {fmt(r['official'], r['unit']):>14}   metric: {r['metric']}")
        print(f"  Same question: {spread_text(r['spread_pct'])}.")


def _bar_rows(r: dict) -> str:
    entries = [(t["team"], t["value"], False) for t in r["teams"]] + [("Ossie (official)", r["official"], True)]
    entries.sort(key=lambda e: -(e[1] or 0))
    top = max(e[1] or 0 for e in entries) or 1
    rows = []
    for name, v, official in entries:
        w = 100 * (v or 0) / top
        rows.append(
            f'<div class="bar-row{" official" if official else ""}">'
            f'<span class="bar-label">{html.escape(name)}</span>'
            f'<span class="bar-track"><span class="bar" style="width:{w:.1f}%"></span></span>'
            f'<span class="bar-value">{fmt(v, r["unit"])}</span></div>'
        )
    return "\n".join(rows)


def render_html(results: list[dict]) -> str:
    cards = []
    for r in results:
        team_rows = "".join(
            f"<tr><td><strong>{html.escape(t['team'])}</strong><br><span class='muted'>{html.escape(t['label'])}</span></td>"
            f"<td class='num'>{fmt(t['value'], r['unit'])}</td>"
            f"<td class='num'>{'' if t['delta_pct'] is None else f'{t['delta_pct']:+.0f}%'}</td>"
            f"<td>{html.escape(t['drift'])}<details><summary>SQL</summary><pre>{html.escape(t['sql'])}</pre></details></td></tr>"
            for t in r["teams"]
        )
        cards.append(f"""
<section class="card">
  <h2>{html.escape(r['question'])}</h2>
  <p class="headline">Four answers: <strong>{spread_text(r['spread_pct'])}</strong>.</p>
  <div class="bars" role="img" aria-label="{html.escape(r['question'])} answered by each team and by the Ossie model">
    {_bar_rows(r)}
  </div>
  <div class="table-wrap"><table>
    <thead><tr><th>Team</th><th class="num">Their number</th><th class="num">vs official</th><th>The one decision that differs</th></tr></thead>
    <tbody>{team_rows}
      <tr class="official-row"><td><strong>Ossie model</strong><br><span class="muted">metric <code>{r['metric']}</code></span></td>
      <td class="num">{fmt(r['official'], r['unit'])}</td><td class="num">official</td>
      <td>{html.escape(r['official_description'])}<details><summary>SQL generated from the model</summary><pre>{html.escape(r['official_sql'])}</pre></details></td></tr>
    </tbody></table></div>
</section>""")
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Semantic drift at Orbitly</title>
<style>
  :root {{ --ink:#1d1d1f; --muted:#6b6b70; --line:#e6e6e9; --accent:#2f5bd3; --grey:#c9c9cf; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; background:#fff; color:var(--ink); font:17px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Inter,Roboto,sans-serif; }}
  main {{ max-width:960px; width:100%; margin:0 auto; padding:32px 20px 64px; }}
  h1 {{ font-size:clamp(28px,4vw,40px); line-height:1.15; margin:0 0 8px; }}
  .lede {{ color:var(--muted); max-width:720px; }}
  .card {{ border-top:1px solid var(--line); padding:28px 0; }}
  h2 {{ font-size:22px; margin:0 0 4px; }}
  .headline {{ margin:0 0 16px; }}
  .bars {{ display:grid; gap:8px; margin:0 0 20px; }}
  .bar-row {{ display:grid; grid-template-columns:150px 1fr 110px; gap:12px; align-items:center; }}
  .bar-label {{ font-size:15px; }}
  .bar-track {{ background:#f3f3f5; border-radius:4px; height:22px; overflow:hidden; }}
  .bar {{ display:block; height:100%; background:var(--grey); }}
  .official .bar {{ background:var(--accent); }}
  .official .bar-label, .official .bar-value {{ font-weight:600; color:var(--accent); }}
  .bar-value {{ text-align:right; font-variant-numeric:tabular-nums; font-size:15px; }}
  .table-wrap {{ overflow-x:auto; }}
  table {{ border-collapse:collapse; width:100%; font-size:15px; }}
  th, td {{ text-align:left; vertical-align:top; padding:10px 8px; border-bottom:1px solid var(--line); }}
  th {{ color:var(--muted); font-weight:500; }}
  .num {{ text-align:right; white-space:nowrap; font-variant-numeric:tabular-nums; }}
  .muted {{ color:var(--muted); font-size:14px; }}
  .official-row td {{ background:#f4f7fe; }}
  details summary {{ cursor:pointer; color:var(--accent); font-size:14px; margin-top:6px; min-height:24px; }}
  pre {{ background:#f6f6f8; padding:12px; border-radius:6px; overflow-x:auto; font-size:13px; line-height:1.45; }}
  code {{ font-size:14px; }}
  @media (max-width:600px) {{
    .bar-row {{ grid-template-columns:1fr 100px; }} .bar-track {{ grid-column:1 / -1; grid-row:2; }}
    thead {{ display:none; }}
    table, tbody {{ display:block; }}
    tr {{ display:grid; grid-template-columns:1fr auto auto; gap:4px 12px; padding:12px 0; border-bottom:1px solid var(--line); }}
    td {{ display:block; border:0; padding:0 4px; }}
    td:nth-child(4) {{ grid-column:1 / -1; }}
    .official-row {{ background:#f4f7fe; }}
  }}
</style></head>
<body><main>
  <h1>Same question, four different answers</h1>
  <p class="lede">Orbitly is a fictional SaaS company. Three teams each wrote a reasonable query for the same
  business question, and each made one judgment call differently. The blue bar is the answer from the
  <a href="https://ossie.apache.org/">Apache Ossie</a> semantic model, where the definition is written once and every tool reads it.</p>
  {''.join(cards)}
  <p class="muted">Generated by <code>uv run lab-drift --html</code> from <code>models/orbitly.ossie.yaml</code> and synthetic data.</p>
</main></body></html>"""


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Show semantic drift across teams.")
    p.add_argument("--html", nargs="?", const=DEFAULT_HTML, type=Path, help="write an HTML report")
    p.add_argument("--json", action="store_true")
    args = p.parse_args(argv)
    results = run(Engine())
    if args.json:
        print(json.dumps(results, indent=2, default=str))
    else:
        print_report(results)
    if args.html:
        args.html.write_text(render_html(results), encoding="utf-8")
        print(f"\nWrote {args.html}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
