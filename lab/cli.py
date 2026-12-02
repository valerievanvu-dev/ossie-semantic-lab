"""Query the Orbitly semantic model from the command line.

    uv run lab-query net_revenue --by invoices.invoice_date:quarter
    uv run lab-query paying_customers mrr --by accounts.region --order -mrr
    uv run lab-query win_rate --where "opportunities.close_date between 2026-01-01,2026-11-30"
    uv run lab-query --list
"""

from __future__ import annotations

import argparse
import json
import sys

from lab.engine import Engine
from lab.model import ModelError


def _parse_where(text: str) -> dict:
    for op in (" not in ", " between ", " in ", ">=", "<=", "!=", "=", ">", "<"):
        if op in text:
            field, value = (s.strip() for s in text.split(op, 1))
            op = op.strip()
            if op in ("in", "not in"):
                return {"field": field, "op": op, "value": [v.strip() for v in value.split(",")]}
            if op == "between":
                return {"field": field, "op": op, "value": [v.strip() for v in value.split(",")]}
            return {"field": field, "op": op, "value": value}
    raise SystemExit(f"cannot parse filter {text!r}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Query Ossie metrics against the Orbitly DuckDB database.")
    p.add_argument("metrics", nargs="*")
    p.add_argument("--by", action="append", default=[], help="dimension, e.g. accounts.region or invoices.invoice_date:month")
    p.add_argument("--where", action="append", default=[], help='filter, e.g. "accounts.region = EMEA"')
    p.add_argument("--order", action="append", default=[], help="column to sort by; prefix with - for descending")
    p.add_argument("--limit", type=int)
    p.add_argument("--sql", action="store_true", help="print the generated SQL")
    p.add_argument("--json", action="store_true")
    p.add_argument("--list", action="store_true", help="list metrics and exit")
    args = p.parse_args(argv)
    eng = Engine()
    if args.list or not args.metrics:
        for info in eng.model.metrics.values():
            print(f"{info.name:<34} {info.describe()['description'][:90]}")
        return 0
    try:
        res = eng.query(args.metrics, args.by, [_parse_where(w) for w in args.where], args.order, args.limit)
    except ModelError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if args.sql:
        print(res["sql"], end="\n\n")
    if args.json:
        print(json.dumps({k: res[k] for k in ("columns", "rows")}, indent=2))
        return 0
    widths = [max(len(c), *(len(_fmt(r[i])) for r in res["rows"])) if res["rows"] else len(c)
              for i, c in enumerate(res["columns"])]
    print("  ".join(c.ljust(w) for c, w in zip(res["columns"], widths)))
    for r in res["rows"]:
        print("  ".join(_fmt(v).ljust(w) for v, w in zip(r, widths)))
    return 0


def _fmt(v) -> str:
    if isinstance(v, float):
        return f"{v:,.4f}" if abs(v) < 1 else f"{v:,.2f}"
    return "" if v is None else str(v)


if __name__ == "__main__":
    sys.exit(main())
