# Project 4: an MCP server for the semantic model

[MCP](https://modelcontextprotocol.io/) (Model Context Protocol) is the standard way AI
apps connect to tools. This server lets any MCP client, such as Claude Desktop, Claude
Code or Cursor, ask Orbitly's governed metrics questions instead of guessing at SQL.

| Tool | What it does |
|---|---|
| `list_metrics` | Every metric with its description and synonyms, plus the model's AI instructions |
| `describe_metric` | One metric's full definition and formula |
| `list_dimensions` | The fields you can group or filter by |
| `query_metrics` | Metrics by dimensions with structured filters. The server writes the SQL. |

It also serves two resources: `ossie://model` (the YAML) and `ossie://instructions`.

Errors come back as data an agent can act on. For example, asking for MRR by invoice
month returns *"no dataset reaches all of [accounts, invoices, subscriptions] through
many-to-one joins"*, so the agent knows to choose a different breakdown.

## Connect it

**Claude Code:**

```bash
claude mcp add orbitly -- uv --directory /absolute/path/to/ossie-semantic-lab run lab-mcp
```

**Claude Desktop:** add this to `claude_desktop_config.json`, then restart:

```json
{
  "mcpServers": {
    "orbitly": {
      "command": "uv",
      "args": ["--directory", "/absolute/path/to/ossie-semantic-lab", "run", "lab-mcp"]
    }
  }
}
```

Then ask: *"Using the orbitly tools, what was revenue by region in Q3 2026, and how many
paying customers does each region have?"*

To point it at your own model and data:
`uv run lab-mcp --model path/to/model.ossie.yaml --db path/to/data.duckdb`.

## Try next

- Watch which tools Claude calls, and in what order, for a vague question like
  "how are we doing?".
- Add a `compare_periods` tool (this quarter against last quarter). It's the most common
  follow-up question.
- Run it over HTTP (`--transport streamable-http`) and deploy it, so it's a live demo
  link rather than a local process.
