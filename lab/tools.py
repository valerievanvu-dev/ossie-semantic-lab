"""Semantic-layer tools for AI agents, shared by the MCP server (project 4) and the
agent evaluation (project 3, condition ``ossie_tools``).

The agent never writes SQL here. It discovers metrics, then asks for
"metric X by dimension Y where Z", and the compiler writes the SQL from the Ossie
model. That turns "did the agent guess the business logic right?" into "did the
agent pick the right metric?".
"""

from __future__ import annotations

from typing import Any

from lab.engine import Engine
from lab.model import ModelError

FILTER_SCHEMA = {
    "type": "object",
    "properties": {
        "field": {"type": "string", "description": "dataset.field, e.g. accounts.region"},
        "op": {"type": "string", "enum": ["=", "!=", ">", ">=", "<", "<=", "in", "not in", "between",
                                          "is null", "is not null", "like"]},
        "value": {"description": "A value; a list for in / not in; [low, high] for between. Dates as YYYY-MM-DD."},
    },
    "required": ["field", "op"],
}

# JSON schemas in the shape the Anthropic Messages API expects for tool definitions.
TOOL_SPECS: list[dict[str, Any]] = [
    {
        "name": "list_metrics",
        "description": "List every governed business metric with its description and synonyms. Call this first.",
        "input_schema": {"type": "object", "properties": {}},
    },
    {
        "name": "describe_metric",
        "description": "Full definition of one metric: description, formula, synonyms and AI instructions.",
        "input_schema": {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]},
    },
    {
        "name": "list_dimensions",
        "description": "List the fields you can group or filter by (dataset.field), optionally for one dataset.",
        "input_schema": {"type": "object", "properties": {"dataset": {"type": "string"}}},
    },
    {
        "name": "query_metrics",
        "description": (
            "Compute governed metrics. The semantic layer writes the SQL and joins, so the business logic "
            "(test-account exclusion, refunds, trials) is always applied. Dimensions are dataset.field; "
            "add :day, :week, :month, :quarter or :year to a date field to group by period. "
            "Filters are structured; use 'between' with [start, end] for date ranges (inclusive)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "metrics": {"type": "array", "items": {"type": "string"}, "minItems": 1},
                "dimensions": {"type": "array", "items": {"type": "string"}},
                "filters": {"type": "array", "items": FILTER_SCHEMA},
                "order_by": {"type": "array", "items": {"type": "string"},
                             "description": "Output column names; prefix with - for descending."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 500},
            },
            "required": ["metrics"],
        },
    },
]


class SemanticTools:
    def __init__(self, engine: Engine | None = None):
        self.engine = engine or Engine()
        self.model = self.engine.model

    def model_overview(self) -> dict:
        ov = self.model.model_instructions()
        ov["datasets"] = {name: " ".join((ds.description or "").split()) for name, ds in self.model.datasets.items()}
        return ov

    def list_metrics(self) -> dict:
        out = []
        for info in self.model.metrics.values():
            d = info.describe()
            item = {"name": d["name"], "description": d["description"]}
            syn = (d.get("ai_context") or {}).get("synonyms")
            if syn:
                item["synonyms"] = syn
            out.append(item)
        return {"model": self.model_overview(), "metrics": out}

    def describe_metric(self, name: str) -> dict:
        return self.model.metric(name).describe()

    def list_dimensions(self, dataset: str | None = None) -> dict:
        dims = self.model.dimensions()
        if dataset:
            if dataset not in self.model.datasets:
                raise ModelError(f"unknown dataset {dataset!r}; known: {', '.join(self.model.datasets)}")
            dims = [d for d in dims if d["name"].startswith(dataset + ".")]
        return {"dimensions": dims, "time_grains": ["day", "week", "month", "quarter", "year"]}

    def query_metrics(self, metrics: list[str], dimensions: list[str] | None = None,
                      filters: list[dict] | None = None, order_by: list[str] | None = None,
                      limit: int | None = 100, include_sql: bool = False) -> dict:
        res = self.engine.query(metrics, dimensions, filters, order_by, min(int(limit or 100), 500))
        out = {"columns": res["columns"], "rows": res["rows"], "row_count": len(res["rows"])}
        if include_sql:
            out["sql"] = res["sql"]
        return out

    def call(self, name: str, args: dict) -> dict:
        """Dispatch a tool call by name; errors come back as data so an agent can recover."""
        try:
            if name == "list_metrics":
                return self.list_metrics()
            if name == "describe_metric":
                return self.describe_metric(args["name"])
            if name == "list_dimensions":
                return self.list_dimensions(args.get("dataset"))
            if name == "query_metrics":
                return self.query_metrics(args["metrics"], args.get("dimensions"), args.get("filters"),
                                          args.get("order_by"), args.get("limit", 100))
            return {"error": f"unknown tool {name}"}
        except (ModelError, KeyError, TypeError, ValueError) as e:
            return {"error": str(e)}
