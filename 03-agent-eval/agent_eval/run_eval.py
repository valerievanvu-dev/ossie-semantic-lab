"""Run the agent evaluation and write a report.

    export ANTHROPIC_API_KEY=...                      # or OPENAI_API_KEY with --provider openai
    uv run lab-eval                                   # all 20 questions x 3 conditions
    uv run lab-eval --provider openai                 # OpenAI (default model gpt-6.2-sol)
    uv run lab-eval --questions q01,q03 --repeats 3   # a quick, repeated subset
    uv run lab-eval --dry-run                         # harness check, no API calls

Results go to 03-agent-eval/results/<timestamp>/: every trace (results.jsonl),
a summary (summary.md, summary.json) and a shareable chart (report.html).
"""

from __future__ import annotations

import argparse
import html
import json
import os
import statistics
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

import yaml

from agent_eval.agent import CONDITIONS, Trace, provider_for, run_agent
from lab.engine import Engine
from lab.tools import SemanticTools

HERE = Path(__file__).resolve().parent.parent
QUESTIONS = HERE / "questions.yaml"
RESULTS = HERE / "results"
DEFAULT_MODELS = {"anthropic": "claude-sonnet-5-5", "openai": "gpt-6.2-sol"}
KEY_ENV = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY"}
LABELS = {"schema_only": "Raw schema only", "with_ossie": "Schema + Ossie model in prompt",
          "ossie_tools": "Ossie semantic-layer tools"}


def load_questions(ids: list[str] | None = None) -> list[dict]:
    qs = yaml.safe_load(QUESTIONS.read_text(encoding="utf-8"))["questions"]
    if ids:
        qs = [q for q in qs if q["id"] in ids]
    return qs


def gold_answers(engine: Engine, questions: list[dict]) -> dict[str, float]:
    return {q["id"]: engine.query([q["gold"]["metric"]], filters=q["gold"].get("filters"))["rows"][0][0]
            for q in questions}


def is_correct(answer: float | None, gold: float) -> bool:
    """Correct means the same number up to rounding, not "close enough".

    Definition mistakes are often small (refunds dated by refund date instead of
    invoice date moved Q3 revenue by 0.02%), so a percentage tolerance would hide
    the very drift this evaluation measures. Allowed: rounding to the whole dollar or
    unit (|gold| >= 100), to 3 decimals for ratios and small values, or 0.01% either way.
    A ratio given as a percentage (33.04 for 0.3304) also counts.
    """
    if answer is None or gold is None:
        return False
    tol = max(1e-4 * abs(gold), 0.5 if abs(gold) >= 100 else 5e-4)
    candidates = [answer] + ([answer / 100] if abs(gold) < 1 else [])
    return any(abs(a - gold) <= tol for a in candidates)


def summarize(rows: list[dict]) -> dict:
    out = {}
    for cond in CONDITIONS:
        rs = [r for r in rows if r["condition"] == cond]
        if not rs:
            continue
        by_kind = {}
        for kind in ("definition_sensitive", "straightforward"):
            k = [r for r in rs if r["kind"] == kind]
            if k:
                by_kind[kind] = {"correct": sum(r["correct"] for r in k), "total": len(k)}
        out[cond] = {
            "label": LABELS[cond],
            "correct": sum(r["correct"] for r in rs), "total": len(rs),
            "accuracy": sum(r["correct"] for r in rs) / len(rs),
            "by_kind": by_kind,
            "errors": sum(1 for r in rs if r["error"]),
            "avg_tool_calls": statistics.mean(len(r["tool_calls"]) for r in rs),
            "input_tokens": sum(r["input_tokens"] for r in rs),
            "output_tokens": sum(r["output_tokens"] for r in rs),
        }
    return out


def write_markdown(path: Path, meta: dict, summary: dict, rows: list[dict]) -> None:
    lines = [f"# Agent evaluation: {meta['model']}", "",
             f"Run {meta['started']}. {meta['questions']} questions x {meta['repeats']} repeat(s)."
             + (" **Dry run: scripted answers, not a real model.**" if meta["dry_run"] else ""), "",
             "| Condition | Accuracy | Definition-sensitive | Straightforward | Avg tool calls | Tokens in / out |",
             "|---|---|---|---|---|---|"]
    for s in summary.values():
        bk = s["by_kind"]
        f = lambda k: f"{bk[k]['correct']}/{bk[k]['total']}" if k in bk else "-"  # noqa: E731
        lines.append(f"| {s['label']} | **{s['accuracy']:.0%}** ({s['correct']}/{s['total']}) | "
                     f"{f('definition_sensitive')} | {f('straightforward')} | {s['avg_tool_calls']:.1f} | "
                     f"{s['input_tokens']:,} / {s['output_tokens']:,} |")
    lines += ["", "## Per question", "", "| Question | Gold | " + " | ".join(LABELS[c] for c in summary) + " |",
              "|---|---|" + "---|" * len(summary)]
    qids = list(dict.fromkeys(r["question_id"] for r in rows))
    for qid in qids:
        qr = [r for r in rows if r["question_id"] == qid]
        cells = []
        for cond in summary:
            cr = [r for r in qr if r["condition"] == cond]
            cells.append(" ".join(("✅" if r["correct"] else "❌") + (f" {r['answer']:,.4g}" if r["answer"] is not None
                                                                     else " no answer") for r in cr))
        lines.append(f"| {qid}: {qr[0]['question']} | {qr[0]['gold']:,.4g} | " + " | ".join(cells) + " |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_html(path: Path, meta: dict, summary: dict) -> None:
    best = max(summary.values(), key=lambda s: s["accuracy"])
    worst = min(summary.values(), key=lambda s: s["accuracy"])
    bars = "".join(
        f'<div class="row{" hi" if s is best else ""}"><span class="lbl">{html.escape(s["label"])}</span>'
        f'<span class="track"><span class="bar" style="width:{100 * s["accuracy"]:.0f}%"></span></span>'
        f'<span class="val">{s["accuracy"]:.0%}</span></div>' for s in summary.values())
    sens = "".join(
        f'<tr><td>{html.escape(s["label"])}</td>'
        + "".join(f'<td class="num">{s["by_kind"][k]["correct"]}/{s["by_kind"][k]["total"]}</td>'
                  if k in s["by_kind"] else "<td class='num'>-</td>"
                  for k in ("definition_sensitive", "straightforward"))
        + f'<td class="num">{s["avg_tool_calls"]:.1f}</td></tr>' for s in summary.values())
    headline = (f"Accuracy rose from {worst['accuracy']:.0%} to {best['accuracy']:.0%} with a semantic model"
                if best is not worst else "Accuracy by condition")
    note = "<p class='warn'>Dry run: scripted answers that exercise the harness. Not a model result.</p>" \
        if meta["dry_run"] else ""
    path.write_text(f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Agent accuracy with and without a semantic model</title>
<style>
 body {{ margin:0; background:#fff; color:#1d1d1f; font:17px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Inter,Roboto,sans-serif; }}
 main {{ max-width:860px; width:100%; margin:0 auto; padding:32px 20px 64px; }}
 h1 {{ font-size:clamp(26px,4vw,36px); line-height:1.2; margin:0 0 8px; }}
 .muted {{ color:#6b6b70; }} .warn {{ color:#8a5a00; background:#fff6e0; padding:10px 12px; border-radius:6px; }}
 .chart {{ display:grid; gap:10px; margin:28px 0; }}
 .row {{ display:grid; grid-template-columns:240px 1fr 56px; gap:12px; align-items:center; }}
 .track {{ background:#f3f3f5; height:26px; border-radius:4px; overflow:hidden; }}
 .bar {{ display:block; height:100%; background:#c9c9cf; }} .hi .bar {{ background:#2f5bd3; }}
 .hi .lbl, .hi .val {{ color:#2f5bd3; font-weight:600; }} .val {{ text-align:right; font-variant-numeric:tabular-nums; }}
 table {{ border-collapse:collapse; width:100%; font-size:15px; }} th, td {{ padding:10px 8px; border-bottom:1px solid #e6e6e9; text-align:left; }}
 th {{ color:#6b6b70; font-weight:500; }} .num {{ text-align:right; font-variant-numeric:tabular-nums; }}
 .wrap {{ overflow-x:auto; }}
 @media (max-width:600px) {{ .row {{ grid-template-columns:1fr 56px; }} .track {{ grid-column:1/-1; grid-row:2; }} }}
</style></head><body><main>
<h1>{html.escape(headline)}</h1>
<p class="muted">{meta['questions']} business questions about a fictional SaaS company, answered by {html.escape(meta['model'])}
({meta['repeats']} run{'s' if meta['repeats'] > 1 else ''} each). An answer counts when it equals the official number up to rounding.</p>
{note}
<div class="chart" role="img" aria-label="{html.escape(headline)}">{bars}</div>
<div class="wrap"><table><thead><tr><th>Condition</th><th class="num">Definition-sensitive</th>
<th class="num">Straightforward</th><th class="num">Avg tool calls</th></tr></thead><tbody>{sens}</tbody></table></div>
<p class="muted">Definition-sensitive questions depend on a business rule the raw tables do not reveal, such as excluding
test accounts, netting refunds or leaving out free trials.</p>
</main></body></html>""", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Evaluate an AI agent with and without an Ossie semantic model.")
    p.add_argument("--provider", choices=["anthropic", "openai"],
                   help="which API to call (default: guessed from --model, else anthropic)")
    p.add_argument("--model", default=os.environ.get("LAB_EVAL_MODEL"),
                   help="model id (default: claude-sonnet-5-5, or gpt-6.2-sol with --provider openai)")
    p.add_argument("--conditions", default=",".join(CONDITIONS))
    p.add_argument("--questions", help="comma-separated ids, e.g. q01,q05")
    p.add_argument("--repeats", type=int, default=1)
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--dry-run", action="store_true", help="use a scripted fake model (no API key, no cost)")
    p.add_argument("--out", type=Path)
    args = p.parse_args(argv)

    conditions = [c.strip() for c in args.conditions.split(",") if c.strip()]
    for c in conditions:
        if c not in CONDITIONS:
            p.error(f"unknown condition {c}; choose from {CONDITIONS}")
    questions = load_questions(args.questions.split(",") if args.questions else None)
    gold = gold_answers(Engine(), questions)

    provider = args.provider or (provider_for(args.model) if args.model else "anthropic")
    if args.dry_run:
        from agent_eval.fake_client import FakeClient, FakeOpenAIClient
        client = FakeOpenAIClient(questions) if provider == "openai" else FakeClient(questions)
        model = f"dry-run (scripted, {provider} API shape)"
    else:
        model = args.model or DEFAULT_MODELS[provider]
        if not os.environ.get(KEY_ENV[provider]):
            print(f"Set {KEY_ENV[provider]} first (or use --dry-run to test the harness).", file=sys.stderr)
            return 2
        if provider == "openai":
            import openai
            client = openai.OpenAI(max_retries=10)
        else:
            import anthropic
            client = anthropic.Anthropic(max_retries=10)  # waits out rate limits (429) with backoff

    local = threading.local()

    def worker(job: tuple[str, dict, int]) -> dict:
        cond, q, rep = job
        if not hasattr(local, "engine"):
            local.engine = Engine()
            local.tools = SemanticTools(local.engine)
        t: Trace = run_agent(client, model, cond, q, local.engine, local.tools, provider=provider)
        row = asdict(t) | {"question": q["question"], "kind": q["kind"], "gold": gold[q["id"]], "repeat": rep}
        row["correct"] = is_correct(t.answer, gold[q["id"]])
        mark = "ok " if row["correct"] else "MISS"
        print(f"  {mark} {cond:<12} {q['id']} answer={t.answer} gold={gold[q['id']]:.6g}"
              + (f"  error={t.error}" if t.error else ""), flush=True)
        return row

    jobs = [(c, q, r) for r in range(args.repeats) for q in questions for c in conditions]
    print(f"Running {len(jobs)} agent runs with {model} ...")
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        rows = list(pool.map(worker, jobs))

    started = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    out = args.out or RESULTS / (started + ("_dry-run" if args.dry_run else ""))
    out.mkdir(parents=True, exist_ok=True)
    meta = {"model": model, "provider": provider, "started": started, "questions": len(questions), "repeats": args.repeats,
            "dry_run": args.dry_run, "conditions": conditions}
    summary = summarize(rows)
    with (out / "results.jsonl").open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, default=str) + "\n")
    (out / "summary.json").write_text(json.dumps({"meta": meta, "summary": summary}, indent=2), encoding="utf-8")
    write_markdown(out / "summary.md", meta, summary, rows)
    write_html(out / "report.html", meta, summary)
    print()
    for s in summary.values():
        print(f"  {s['label']:<34} {s['accuracy']:>5.0%}  ({s['correct']}/{s['total']})  "
              f"tokens in/out {s['input_tokens']:,}/{s['output_tokens']:,}")
    print(f"\nWrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
