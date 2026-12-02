<!--
 Licensed to the Apache Software Foundation (ASF) under one
 or more contributor license agreements.  See the NOTICE file
 distributed with this work for additional information
 regarding copyright ownership.  The ASF licenses this file
 to you under the Apache License, Version 2.0 (the
 "License"); you may not use this file except in compliance
 with the License.  You may obtain a copy of the License at

   http://www.apache.org/licenses/LICENSE-2.0

 Unless required by applicable law or agreed to in writing,
 software distributed under the License is distributed on an
 "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY
 KIND, either express or implied.  See the License for the
 specific language governing permissions and limitations
 under the License.
-->

# Apache Ossie <> Apache Superset converter

Converts between Ossie semantic models and [Apache Superset](https://superset.apache.org/)
dataset import/export bundles, in both directions. No running Superset instance is needed.

- **Export** (`ossie_to_superset`) writes a bundle that Superset's *Datasets › Import*
  dialog (or `superset import-datasources`) accepts: `metadata.yaml`, one
  `databases/<name>.yaml` and one `datasets/<database>/<table>.yaml` per dataset.
- **Import** (`superset_to_ossie`) reads a bundle from *Datasets › Export* as a ZIP,
  a directory, or a single dataset YAML file, and writes an Ossie document.

Ossie input and output use the flat document format.

## Installation

```bash
pip install "apache-ossie @ git+https://github.com/apache/ossie@main#subdirectory=python"
pip install -e .        # from this directory, or: uv sync
```

Python 3.11 or later is required.

## Usage

```bash
# Ossie -> a ZIP to upload in Superset (Datasets > Import)
ossie-superset export -i semantic_model.yaml -o bundle.zip \
    --database-name warehouse --database-uri "postgresql://user@host/db"

# Attach to a database that already exists in Superset instead of creating one
ossie-superset export -i semantic_model.yaml -o bundle.zip --database-uuid <uuid-from-a-superset-export>

# Put cross-dataset metrics on generated joined virtual datasets
ossie-superset export -i semantic_model.yaml -o bundle --joined-datasets

# Superset export -> Ossie
ossie-superset import -i dataset_export_20261201.zip -o semantic_model.yaml --name warehouse
```

| Option | Effect |
|---|---|
| `--database-name/-uri/-uuid` | Database the datasets belong to. Without them, a model imported from Superset reuses its original databases; otherwise a database named `ossie` with a placeholder URI is written. |
| `--sql-dialect` | sqlglot dialect for written expressions (default: from the URI scheme). |
| `--dialect` | Prefer this `nonportable_dialects` entry, e.g. `POSTGRES`, over the portable `sql`. |
| `--joined-datasets` | See [cross-dataset metrics](#cross-dataset-metrics). |
| `--no-roundtrip-metadata` | Omit the `extra.ossie` block. Import then cannot restore Ossie-only properties. |

Issues (anything lost, approximated or skipped) are printed to stderr, grouped by type.

### Python API

```python
from ossie_superset import OssieToSupersetConverter, SupersetToOssieConverter, read_bundle, write_bundle

result = OssieToSupersetConverter(database_name="warehouse").convert(model)   # OssieSemanticModel
write_bundle(result.output, Path("bundle.zip"), as_zip=True)
result.issues   # [ConverterIssue(issue_type, element_name, detail), ...]

model = SupersetToOssieConverter("warehouse").convert(read_bundle(Path("export.zip"))).output
```

## Mapping

| Ossie | Superset | Notes |
|---|---|---|
| model `name`, `description` | (none) | Kept in the round-trip block. |
| dataset with a table `source` (`catalog.schema.table`) | physical dataset (`catalog`, `schema`, `table_name`) | |
| dataset with a query `source` | virtual dataset (`sql`), `table_name` = dataset name | |
| `description` | `description` | Datasets, columns and metrics. |
| field whose expression is its own column | physical column (`expression: null`) | |
| any other field | calculated column (`expression`) | |
| `dimension.is_time` / temporal `datatype` | `is_dttm`; first time field → `main_dttm_col` | |
| `datatype` | `type` | `GEOGRAPHY`, `JSON` etc. import as `Opaque`. |
| dataset-scoped metric | metric on that dataset | Field references are inlined; `source.col` becomes `col`. |
| model-scoped metric on one dataset | metric on that dataset | |
| model-scoped metric across datasets | dropped, or on a joined dataset | See below. |
| `relationships` | (none) | Kept in the round-trip block. |
| `ai_context`, `label`, keys | (none) | Kept in the round-trip block. |
| `nonportable_extensions[SUPERSET]` | uuids, `verbose_name`, `d3format`, `currency`, `extra`, cache settings, inactive columns, Jinja columns and metrics | Restored on export, so Superset → Ossie → Superset is lossless. |

On import, Superset metric SQL refers to physical columns, while an Ossie dataset-scoped
metric refers to declared fields. A reference stays unqualified when it is a declared
field whose expression is that same column; anything else becomes `source.column`.

### Cross-dataset metrics

Superset datasets have no joins between them, so a metric like
`SUM(CASE WHEN NOT customers.is_test THEN orders.amount END)` has nowhere to live. By
default it is reported as `CROSS_DATASET_METRIC_DROPPED` and kept in the round-trip block.
With `--joined-datasets`, the converter generates a virtual dataset `<anchor>_joined` that
left-joins the anchor dataset to every dataset it reaches through many-to-one
relationships, and places the metric there. Columns are named `<dataset>__<field>`.

Joining is only safe when every aggregate in the metric aggregates the same anchor
dataset. A metric such as `SUM(orders.amount) / COUNT(DISTINCT customers.id)` aggregates
two datasets; on a join, the count would only see customers that have orders. Such
metrics are always dropped rather than exported with a different value.

### Round trips

Export writes an `extra.ossie` block on each dataset, column and metric with the
original Ossie element and the values as exported. On import, an element whose Superset
values are unchanged is restored exactly. An element edited in Superset keeps the
Superset edit (reported as `EDITED_IN_SUPERSET`) and inherits the Ossie-only properties.

## Issues

| Issue | Direction | Meaning |
|---|---|---|
| `CROSS_DATASET_METRIC_DROPPED` | export | No single Superset dataset can compute the metric. |
| `CROSS_DATASET_METRIC_JOINED` | export | Placed on a generated joined dataset. |
| `RELATIONSHIPS_NOT_REPRESENTABLE` | export | Superset has no relationships. |
| `MEASURE_REFERENCE_UNSUPPORTED` | export | `AGG(...)` has no Superset form. |
| `DIALECT_UNAVAILABLE` | export | No portable expression; another dialect was used. |
| `METRIC_NAME_COLLISION` | both | Renamed to avoid a clash. |
| `DATASET_NAME_COLLISION` | import | Same `table_name` twice; qualified with the schema. |
| `TEMPLATED_SQL` | import | Jinja: virtual SQL kept as the source; columns and metrics skipped and kept in the extension. |
| `INACTIVE_COLUMN_SKIPPED` | import | Kept in the extension. |
| `TYPE_NOT_PORTABLE` | import | `Opaque` used; the Superset type is kept. |
| `EDITED_IN_SUPERSET` | import | Superset edit wins over the round-trip block. |
| `ASSET_IGNORED` | import | Charts, dashboards and saved queries are not semantic definitions. |
| `EXPRESSION_UNPARSED` | import | Kept verbatim. |

## Tests

```bash
uv run pytest
```

- Round trips in both directions for the Ossie example models, as directory and ZIP.
- A realistic Superset export fixture (`tests/fixtures/superset_export`).
- Execution: every exported metric runs in DuckDB the way Superset queries a dataset and
  is compared with hand-computed values.
- Conformance: written keys are those Superset's `ImportV1*Schema` accepts
  (`tests/superset_schema.py`), and imported models validate against the Ossie JSON schema.

Not covered yet: an integration test against a running Superset instance.
