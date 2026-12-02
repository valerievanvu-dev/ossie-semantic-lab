"""Tests for projects 1-4 and the end-to-end Superset check on the Orbitly model."""

from __future__ import annotations

import json
import sys
import textwrap
from pathlib import Path

import anyio
import pytest
import yaml

from lab.engine import Engine
from lab.model import ModelError
from lab.validate import validate

ROOT = Path(__file__).resolve().parent.parent
QUESTIONS = yaml.safe_load((ROOT / "03-agent-eval" / "questions.yaml").read_text())["questions"]


@pytest.fixture(scope="module")
def engine() -> Engine:
    return Engine()


# --- Project 1: validation ------------------------------------------------------------
def test_orbitly_model_is_valid():
    findings, model = validate(ROOT / "models" / "orbitly.ossie.yaml")
    assert model is not None and [f for f in findings if f.level == "error"] == []


BROKEN = {
    "aggregate in a field": ("fields:\n      - {name: total, expression: {sql: SUM(amount)}}", "row-level"),
    "unknown field in metric": ("fields:\n      - {name: amount, expression: {sql: amount}}\n    metrics:\n"
                                "      - {name: m, expression: {sql: SUM(price)}}", "not a declared field"),
    "field and metric share a name": ("fields:\n      - {name: amount, expression: {sql: amount}}\n    metrics:\n"
                                      "      - {name: amount, expression: {sql: SUM(amount)}}", "more than once"),
    "missing expression": ("fields:\n      - {name: amount}", "expression"),
}


@pytest.mark.parametrize("case", BROKEN, ids=list(BROKEN))
def test_validator_catches_mistakes(case, tmp_path):
    body, needle = BROKEN[case]
    p = tmp_path / "m.yaml"
    p.write_text(textwrap.dedent(f"""\
        version: "0.3.0.dev0"
        name: broken
        datasets:
          - name: t
            source: s.t
        """) + "    " + body + "\n")
    findings, _ = validate(p)
    errors = [str(f) for f in findings if f.level == "error"]
    assert errors and any(needle in e for e in errors), errors


# --- Compiler -----------------------------------------------------------------------------
@pytest.mark.parametrize("q", QUESTIONS, ids=[q["id"] for q in QUESTIONS])
def test_compiler_matches_independent_sql(engine, q):
    got = engine.query([q["gold"]["metric"]], filters=q["gold"].get("filters"))["rows"][0][0]
    want = float(engine.con.execute(q["check_sql"]).fetchone()[0])
    assert got == pytest.approx(want, rel=1e-9)


@pytest.mark.parametrize("metric,dim", [("net_revenue", "accounts.region"), ("paying_customers", "subscriptions.plan"),
                                         ("closed_won_amount", "opportunities.owner"),
                                         ("refund_amount", "accounts.segment")])
def test_no_fan_out_when_slicing(engine, metric, dim):
    """Additive metrics sliced by a dimension must add back up to the unsliced total."""
    total = engine.scalar(metric)
    parts = engine.query([metric], [dim])["rows"]
    if metric == "paying_customers" and dim == "subscriptions.plan":
        assert sum(r[1] or 0 for r in parts) >= total  # one customer can hold several plans
    else:
        assert sum(r[1] or 0 for r in parts) == pytest.approx(total)


def test_time_grain_and_filters(engine):
    res = engine.query(["net_revenue"], ["invoices.invoice_date:quarter"],
                       [{"field": "invoices.invoice_date", "op": "between", "value": ["2026-01-01", "2026-12-31"]}])
    assert [r[0] for r in res["rows"]] == ["2026-01-01", "2026-04-01", "2026-07-01", "2026-10-01"]
    q3 = engine.scalar("net_revenue", [{"field": "invoices.invoice_date", "op": "between",
                                        "value": ["2026-07-01", "2026-09-30"]}])
    assert res["rows"][2][1] == pytest.approx(q3)


def test_unreachable_dimension_is_a_clear_error(engine):
    with pytest.raises(ModelError, match="many-to-one"):
        engine.query(["mrr"], ["invoices.invoice_date:month"])


def test_unknown_names_are_clear_errors(engine):
    with pytest.raises(ModelError, match="unknown metric"):
        engine.query(["revenue"])
    with pytest.raises(ModelError, match="unknown field"):
        engine.query(["net_revenue"], ["accounts.country"])


# --- Project 2: drift demo ----------------------------------------------------------------
def test_drift_demo(engine):
    from drift_demo.drift import render_html, run
    results = run(engine)
    assert len(results) == 4
    for r in results:
        assert r["official"] == pytest.approx(engine.scalar(r["metric"], r["filters"]))
        assert all(t["value"] is not None for t in r["teams"])
        assert any(abs(t["delta_pct"]) > 1 for t in r["teams"]), "each scenario should show real drift"
    assert "<html" in render_html(results)


# --- Project 3: evaluation harness ----------------------------------------------------------
@pytest.mark.parametrize("provider", ["anthropic", "openai"])
def test_eval_dry_run_end_to_end(tmp_path, provider):
    from agent_eval.run_eval import main
    assert main(["--dry-run", "--provider", provider, "--workers", "2", "--out", str(tmp_path)]) == 0
    summary = json.loads((tmp_path / "summary.json").read_text())["summary"]
    assert {c: s["accuracy"] for c, s in summary.items()} == {
        "schema_only": 1.0, "with_ossie": 1.0, "ossie_tools": 1.0}
    assert (tmp_path / "report.html").exists() and (tmp_path / "summary.md").exists()


def test_provider_is_guessed_from_model():
    from agent_eval.agent import provider_for
    assert provider_for("claude-sonnet-5-5") == "anthropic" and provider_for("gpt-6.2-sol") == "openai"


def test_scoring():
    from agent_eval.run_eval import is_correct
    assert is_correct(806_155, 806_154.88) and is_correct(806_154.88, 806_154.88)
    assert not is_correct(806_331.16, 806_154.88)   # refunds by refund date: a real definition error
    assert is_correct(0.3304, 0.330434) and is_correct(33.04, 0.330434) and not is_correct(0.3415, 0.330434)
    assert is_correct(86, 86.0) and not is_correct(87, 86.0) and not is_correct(None, 1)


def test_run_sql_is_read_only(engine):
    from agent_eval.agent import run_sql
    assert "error" in run_sql(engine, "DELETE FROM raw.accounts")
    assert "error" in run_sql(engine, "DROP TABLE raw.accounts")
    assert run_sql(engine, "SELECT COUNT(*) FROM raw.accounts")["rows"][0][0] == 432


# --- Project 4: MCP server ---------------------------------------------------------------------
def test_mcp_server_over_stdio():
    from mcp import StdioServerParameters
    from mcp.client import Client

    async def go():
        params = StdioServerParameters(command=sys.executable, args=["-m", "mcp_server.server"], cwd=str(ROOT))
        async with Client(params) as c:
            names = {t.name for t in (await c.list_tools()).tools}
            assert names == {"list_metrics", "describe_metric", "list_dimensions", "query_metrics"}
            r = await c.call_tool("query_metrics", {"metrics": ["paying_customers"]})
            assert json.loads(r.content[0].text)["rows"] == [[86]]
            r = await c.call_tool("query_metrics", {"metrics": ["nope"]})
            assert "error" in json.loads(r.content[0].text)
            res = await c.read_resource("ossie://model")
            assert "orbitly_saas" in res.contents[0].text

    anyio.run(go)


# --- Project 5 on the real model: Superset computes the official numbers --------------------
def test_superset_export_of_orbitly_matches_official_numbers(engine):
    from ossie_superset import OssieToSupersetConverter
    bundle = OssieToSupersetConverter(sql_dialect="duckdb", joined_datasets=True).convert(engine.model.doc).output
    checked = 0
    for d in bundle.datasets.values():
        source = f"({d['sql']}) AS virtual_table" if d["sql"] else f"{d['schema']}.{d['table_name']}"
        for m in d["metrics"]:
            block = m["extra"]["ossie"]
            name = block["metric"]["name"] if block["scope"] == "model" else f"{d['table_name']}.{m['metric_name']}"
            got = engine.con.execute(f"SELECT {m['expression']} FROM {source}").fetchone()[0]
            assert float(got) == pytest.approx(engine.scalar(name)), name
            checked += 1
    assert checked == 14  # net_revenue and refund_rate aggregate two datasets and are not exported
