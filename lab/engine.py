"""Run compiled metric queries against the local DuckDB database."""

from __future__ import annotations

import datetime as dt
import decimal
from pathlib import Path
from typing import Any

import duckdb

from lab.compiler import Compiler, CompiledQuery
from lab.data_gen import DEFAULT_DB, generate
from lab.model import DEFAULT_MODEL, SemanticModel


def connect(db_path: Path = DEFAULT_DB) -> duckdb.DuckDBPyConnection:
    """Open the Orbitly database read-only, generating it on first use."""
    if not db_path.exists():
        generate(db_path)
    return duckdb.connect(str(db_path), read_only=True)


def jsonable(v: Any) -> Any:
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    return v


class Engine:
    def __init__(self, model_path: Path = DEFAULT_MODEL, db_path: Path = DEFAULT_DB):
        self.model = SemanticModel.load(model_path)
        self.compiler = Compiler(self.model)
        self.con = connect(db_path)

    def compile(self, **kw) -> CompiledQuery:
        return self.compiler.compile(**kw)

    def query(self, metrics: list[str], dimensions: list[str] | None = None,
              filters: list[dict] | None = None, order_by: list[str] | None = None,
              limit: int | None = None) -> dict:
        cq = self.compiler.compile(metrics, dimensions, filters, order_by, limit)
        rows = self.con.execute(cq.sql).fetchall()
        return {"columns": cq.columns, "rows": [[jsonable(v) for v in r] for r in rows], "sql": cq.sql}

    def scalar(self, metric: str, filters: list[dict] | None = None) -> float | None:
        res = self.query([metric], filters=filters)
        return res["rows"][0][0] if res["rows"] else None
