# Project 5: an Apache Superset converter for Apache Ossie

**Goal:** contribute a real converter to [apache/ossie-converters](https://github.com/apache/ossie-converters).

**Why Superset:** the repository already has about 30 converters (dbt, Snowflake, Looker,
Cube, Lightdash...). Issue [#44](https://github.com/apache/ossie-converters/issues/44)
asks for an Apache Superset converter. It was opened in July 2026 and, when this was
built, had no comments, no assignee and no linked pull request. Superset is also an
Apache project, which makes it an easy case to argue for.

`superset/` is written to drop straight into that repository: same layout, packaging,
license headers, issue-reporting pattern and test style as the existing converters.

## Try it

```bash
cd superset && uv sync && uv run pytest             # 109 tests
uv run ossie-superset export -i ../../models/orbitly.ossie.yaml -o /tmp/orbitly.zip --joined-datasets
uv run ossie-superset import -i tests/fixtures/superset_export -o /tmp/warehouse.yaml --name warehouse
```

From the repo root, `uv run pytest tests/test_lab.py -k superset` also checks that the
exported Orbitly metrics give the official numbers in DuckDB.

## Contribution plan

1. **Comment on issue #44** with [`ISSUE_COMMENT.md`](ISSUE_COMMENT.md). It credits the
   author, shows results, and asks before opening a pull request. Apache projects value
   that order.
2. **Wait a few days** for the author or a maintainer to reply. Join the
   [Ossie Slack](https://join.slack.com/t/apache-ossie/shared_invite/zt-4drnzih1v-T0tcnaZZoLlddLh_plY~bw)
   and mention the comment there too.
3. **Fork apache/ossie-converters**, copy `superset/` in, and switch its `apache-ossie`
   source to the submodule (`{ path = "../ossie/python", editable = true }`). Run
   `uv lock` and the tests. Add the `interop/manifest.yaml` entry from `PR_DESCRIPTION.md`.
4. **Open the pull request** with [`PR_DESCRIPTION.md`](PR_DESCRIPTION.md).
5. **Companion pull request in apache/ossie**: add `SUPERSET` to the table in
   `extensions/vendors.md` (rows are alphabetical).
6. **Nice follow-up**: an optional integration test that imports the bundle into a
   Superset Docker container.

Before contributing, read their
[CONTRIBUTING.md](https://github.com/apache/ossie/blob/main/CONTRIBUTING.md). Apache
projects may ask for an Individual Contributor License Agreement for larger contributions.
