"""An MCP (Model Context Protocol) server that serves an Apache Ossie semantic model to AI agents.

Any MCP client, such as Claude Desktop, Claude Code or Cursor, can connect and ask
for governed metrics by name instead of writing SQL against raw tables.

Tools:      list_metrics, describe_metric, list_dimensions, query_metrics
Resources:  ossie://model (the YAML), ossie://instructions (the model's AI guidance)

Run it:
    uv run lab-mcp                                  # stdio, for desktop clients
    uv run lab-mcp --model path/to/model.ossie.yaml --db path/to/data.duckdb
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field

from mcp.server.mcpserver import MCPServer
from lab.data_gen import DEFAULT_DB
from lab.engine import Engine
from lab.model import DEFAULT_MODEL, ModelError
from lab.tools import SemanticTools

FilterList = Annotated[
    list[dict[str, Any]] | None,
    Field(description="Structured filters: [{field: 'accounts.region', op: '=', value: 'EMEA'}]. "
                      "Ops: =, !=, >, >=, <, <=, in, not in, between, is null, is not null, like. "
                      "Use between with [start, end] (inclusive, YYYY-MM-DD) for date ranges."),
]


def build_server(model_path: Path = DEFAULT_MODEL, db_path: Path = DEFAULT_DB) -> MCPServer:
    tools = SemanticTools(Engine(model_path, db_path))
    overview = tools.model_overview()
    instructions = (
        f"Semantic layer for '{overview['name']}'. {overview['description']} "
        "Always answer business questions with these governed metrics rather than guessing definitions. "
        "Start with list_metrics, then query_metrics. "
        + (overview["ai_context"].get("instructions", "") if overview.get("ai_context") else "")
    )
    server = MCPServer(name="ossie-semantic-layer", instructions=instructions, version="0.1.0")

    @server.tool(description="List every governed business metric with its description and synonyms. "
                             "Call this first to find the right metric for a question.")
    def list_metrics() -> dict:
        return tools.list_metrics()

    @server.tool(description="Full definition of one metric: description, formula, synonyms and AI instructions.")
    def describe_metric(name: Annotated[str, Field(description="Metric name from list_metrics")]) -> dict:
        try:
            return tools.describe_metric(name)
        except ModelError as e:
            return {"error": str(e)}

    @server.tool(description="List the fields you can group or filter by, written dataset.field.")
    def list_dimensions(dataset: Annotated[str | None, Field(description="Only this dataset")] = None) -> dict:
        try:
            return tools.list_dimensions(dataset)
        except ModelError as e:
            return {"error": str(e)}

    @server.tool(description=(
        "Compute governed metrics. The semantic layer writes the SQL and joins, so business rules such as "
        "test-account exclusion, refunds and trials are always applied. Group a date field by period with "
        "dataset.field:month (or :day, :week, :quarter, :year)."))
    def query_metrics(
        metrics: Annotated[list[str], Field(description="One or more metric names", min_length=1)],
        dimensions: Annotated[list[str] | None, Field(description="Group-by fields, e.g. ['accounts.region']")] = None,
        filters: FilterList = None,
        order_by: Annotated[list[str] | None, Field(description="Output columns; prefix - for descending")] = None,
        limit: Annotated[int, Field(ge=1, le=500)] = 100,
        include_sql: Annotated[bool, Field(description="Also return the generated SQL")] = False,
    ) -> dict:
        try:
            return tools.query_metrics(metrics, dimensions, filters, order_by, limit, include_sql)
        except ModelError as e:
            return {"error": str(e)}

    @server.resource("ossie://model", name="Ossie semantic model", mime_type="application/yaml",
                     description="The full Apache Ossie semantic model behind these tools.")
    def model_yaml() -> str:
        return Path(tools.model.path).read_text(encoding="utf-8")

    @server.resource("ossie://instructions", name="Model AI instructions", mime_type="application/json")
    def model_instructions() -> str:
        return json.dumps(overview, indent=2)

    return server


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Serve an Ossie semantic model over MCP.")
    p.add_argument("--model", type=Path, default=DEFAULT_MODEL)
    p.add_argument("--db", type=Path, default=DEFAULT_DB)
    p.add_argument("--transport", choices=["stdio", "streamable-http"], default="stdio")
    args = p.parse_args(argv)
    build_server(args.model.resolve(), args.db.resolve()).run(transport=args.transport)


if __name__ == "__main__":
    main()
