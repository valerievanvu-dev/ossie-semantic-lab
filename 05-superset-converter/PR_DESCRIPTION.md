# Draft: pull request description for apache/ossie-converters

Title: **feat(superset): add Apache Superset dataset bundle converter**

---

Closes #44.

Adds `superset/`, a bidirectional converter between Ossie semantic models and Apache
Superset dataset import/export bundles (format `1.0.0`), following the v1 scope proposed
in #44.

**What it does**

- `ossie-superset export`: Ossie model → Superset bundle (directory or ZIP that Superset's
  Datasets › Import dialog accepts). Table sources become physical datasets, query sources
  become virtual datasets, fields become physical or calculated columns, and metrics have
  their field references inlined, because Superset metrics are SQL over physical columns.
- `ossie-superset import`: Superset bundle (directory, ZIP or single dataset YAML) → Ossie
  model. A metric's references to anything other than a plain declared field become
  `source.column`, as the spec's name-resolution rules require.
- Superset-only properties (UUIDs, formats, currency, certification, cache settings) are
  kept in a versioned `SUPERSET` extension, so Superset → Ossie → Superset is lossless.
- Ossie-only properties (relationships, `ai_context`, keys, labels) are kept in an
  `extra.ossie` round-trip block, so Ossie → Superset → Ossie is identical. An element
  edited in Superset after export wins, with its Ossie-only properties carried over.

**What is not converted (reported as issues)**

- Relationships: Superset has no relationship model.
- Cross-dataset metrics: reported by default. With `--joined-datasets`, a metric whose
  aggregates share one anchor dataset is placed on a generated virtual dataset that joins
  the anchor many-to-one to its neighbours. A metric that aggregates two datasets
  (`SUM(orders.x) / COUNT(DISTINCT customers.id)`) is never placed, because the join would
  change its value.
- Jinja-templated SQL: kept verbatim and reported, never executed.
- `AGG(source.measure)` metrics: Superset has no measure relations.

**Tests** (109, `uv run pytest`)

- Round trips in both directions, as directory and ZIP, with and without joined datasets,
  for the `ossie/examples` models.
- A realistic Superset export fixture: physical and virtual datasets, calculated columns,
  formatted metrics, Jinja, an inactive column, a non-portable type, a metric/column name
  clash and an ignored chart.
- Execution: every exported metric is run in DuckDB the way Superset queries a dataset and
  compared with hand-computed values.
- Conformance: every key written is one that Superset's `ImportV1*Schema` accepts (field
  lists from apache/superset `d5cacf6c`), and imported models validate against
  `core-spec/ossie-schema.json`.

**Not yet done**

- An integration test against a running Superset instance (Docker). Happy to add it as an
  optional test if maintainers want it in this pull request.
- Registering `superset` in `interop/manifest.yaml` (snippet ready; see below).
- `SUPERSET` in `extensions/vendors.md` (companion pull request in apache/ossie).

```yaml
  superset:
    cwd: superset
    toolchain: uv
    prepare: [uv, sync, --locked, --no-dev]
    import: [uv, run, --no-sync, ossie-superset, import, -i, '{input}', -o, '{output}']
    export: [uv, run, --no-sync, ossie-superset, export, -i, '{input}', -o, '{output}']
    native_format: superset
    output: directory
```
