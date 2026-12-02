# Ossie Semantic Lab

Five hands-on projects with [Apache Ossie](https://ossie.apache.org/) (incubating), the
open, vendor-neutral standard for defining business metrics once and sharing them across
BI (business intelligence) tools and AI agents. Ossie was formerly called Open Semantic
Interchange (OSI).

Everything runs locally on one synthetic dataset for **Orbitly**, a fictional B2B SaaS
company, and one semantic model: [`models/orbitly.ossie.yaml`](models/orbitly.ossie.yaml).

| # | Project | What it shows |
|---|---|---|
| 1 | [Write and validate a model](01-model/) | The Ossie format, checked against Apache's official schema and SDK |
| 2 | [Semantic drift demo](02-drift-demo/) | Four teams, one question, answers up to 6x apart, and the one official number |
| 3 | [AI agent evaluation](03-agent-eval/) | An AI agent's accuracy (Claude or OpenAI) on 20 questions with and without the semantic model |
| 4 | [MCP server](04-mcp-server/) | Governed metrics as tools for Claude Desktop, Claude Code or Cursor |
| 5 | [Apache Superset converter](05-superset-converter/) | A contribution to apache/ossie-converters, ready for a pull request |

## Quick start

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync                          # installs everything, including Apache's ossie SDK from GitHub
uv run lab-validate --report     # 1. validate the model
uv run lab-drift --html          # 2. drift report -> 02-drift-demo/report.html
uv run lab-eval --dry-run        # 3. harness check (a real run needs OPENAI_API_KEY; --provider anthropic for Claude)
uv run lab-mcp                   # 4. MCP server on stdio (see 04-mcp-server for client setup)
uv run pytest                    # 40 tests; the converter has 109 more in 05-superset-converter/superset
```

The database (`data/orbitly.duckdb`) is generated on first use from a fixed seed, so
everyone gets identical numbers. To regenerate it: `uv run lab-generate-data`.

Ask the model anything from the command line:

```bash
uv run lab-query --list
uv run lab-query net_revenue --by invoices.invoice_date:quarter --where "invoices.invoice_date >= 2026-01-01"
uv run lab-query paying_customers mrr --by accounts.region --order=-mrr
uv run lab-query win_rate --where "opportunities.close_date between 2026-01-01,2026-12-31" --sql
```

## How it fits together

```
models/orbitly.ossie.yaml  ── the single source of truth
        │
        ├── lab/model.py      load it with Apache's ossie SDK, index fields, metrics, joins
        ├── lab/validate.py   schema + SDK + semantic checks            (project 1)
        ├── lab/compiler.py   "metric X by Y where Z" -> DuckDB SQL      (projects 2, 3, 4)
        │       └── each aggregate is anchored on its own dataset and joins only
        │           many-to-one, so slicing never double counts
        ├── lab/tools.py      list/describe/query tools for agents       (projects 3, 4)
        └── ossie_superset    Ossie <-> Superset bundles                 (project 5)
```

## Data

| Table | Rows | Notes |
|---|---|---|
| `raw.accounts` | 432 | including 12 internal test accounts (`is_test`) |
| `raw.subscriptions` | 156 | 98 active, 18 cancelled, 40 free trials at list price |
| `raw.invoices` | 1,472 | paid, open and void; monthly and annual billing |
| `raw.refunds` | 53 | |
| `raw.opportunities` | 454 | open, won and lost; new business and expansion |

The data runs from mid-2024 to an as-of date of 2026-11-30.

## Notes

- `apache-ossie` isn't on PyPI yet, so `uv sync` installs it from github.com/apache/ossie.
- `vendor/ossie/` holds Apache's JSON schema (Apache License 2.0, see its NOTICE).
- The query compiler is a teaching implementation of Ossie's query ideas, not a
  conforming engine.
