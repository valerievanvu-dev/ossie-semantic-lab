# Licensed to the Apache Software Foundation (ASF) under one
# or more contributor license agreements.  See the NOTICE file
# distributed with this work for additional information
# regarding copyright ownership.  The ASF licenses this file
# to you under the Apache License, Version 2.0 (the
# "License"); you may not use this file except in compliance
# with the License.  You may obtain a copy of the License at
#
#   http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing,
# software distributed under the License is distributed on an
# "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY
# KIND, either express or implied.  See the License for the
# specific language governing permissions and limitations
# under the License.

"""Export: Apache Ossie semantic model -> Superset dataset bundle.

Mapping
-------
Ossie dataset        -> Superset dataset. A table ``source`` (``catalog.schema.table``)
                        becomes a physical dataset; a query ``source`` becomes a
                        virtual dataset whose ``sql`` is the query.
Ossie field          -> column. A field that is just its own source column stays a
                        physical column; anything else becomes a calculated column
                        (``expression``).
dimension.is_time    -> ``is_dttm``; the first time field is ``main_dttm_col``.
datatype             -> ``type``.
dataset metric       -> metric on that dataset, with field references inlined
                        (Superset metrics are SQL over physical columns only).
model metric         -> metric on the one dataset it uses. Metrics that span
                        datasets are dropped (reported), or with ``joined_datasets``
                        placed on a generated virtual dataset that joins the
                        anchor dataset to its many-to-one neighbours.
relationships,       -> no Superset equivalent. Kept, with everything else Superset
ai_context, labels      cannot hold, in a round-trip block under ``extra.ossie`` so
                        import restores the Ossie model exactly.
SUPERSET extension   -> Superset-only properties (uuids, formats, cache settings...)
                        are written back, so Superset -> Ossie -> Superset is lossless.
"""

from __future__ import annotations

import copy
import uuid
from collections import deque
from datetime import datetime, timezone
from typing import Any

from ossie import OssieDataset, OssieExpression, OssieField, OssieMetric, OssieSemanticModel
from sqlglot import exp

from ossie_superset import expressions as ex
from ossie_superset.bundle import EXPORT_VERSION, SupersetBundle, safe_name
from ossie_superset.converter_issues import (ConversionResult, ConverterIssue,
                                             ConverterIssueType as T)
from ossie_superset.types_map import TEMPORAL, ossie_type_to_superset, superset_type_to_ossie

VENDOR = "SUPERSET"
RT_KEY = "ossie"
RT_VERSION = 1
NAMESPACE = uuid.UUID("6f1d1c39-5d0a-4b8e-9a0e-3f0c2b5e7a11")
DEFAULT_URI = "postgresql://superset:XXXXXXXXXX@localhost:5432/analytics"


def _uuid(*parts: str) -> str:
    return str(uuid.uuid5(NAMESPACE, "/".join(parts)))


def _dump(model: Any) -> dict:
    return model.model_dump(mode="json", by_alias=True, exclude_none=True)


def superset_ext(obj: Any) -> dict:
    for e in getattr(obj, "nonportable_extensions", None) or []:
        if e.vendor_name.upper() == VENDOR:
            return copy.deepcopy(e.data or {})
    return {}


PORTABLE_DIALECTS = ("OSSIE_SQL_2026", "ANSI_SQL")


def portable_sql(e: OssieExpression, prefer: str | None = None) -> str:
    """The expression text to use: the preferred dialect, else ``sql``, else a portable
    dialect entry (OSSIE_SQL_2026, ANSI_SQL), else the first entry."""
    entries = e.nonportable_dialects or []
    if prefer:
        for d in entries:
            if str(d.dialect).upper() == prefer:
                return d.expression
    if e.sql:
        return e.sql
    for name in PORTABLE_DIALECTS:
        for d in entries:
            if str(d.dialect).upper() == name:
                return d.expression
    if not entries:
        raise ValueError("expression has neither sql nor nonportable_dialects")
    return entries[0].expression


def is_time(f: OssieField) -> bool:
    if f.dimension is not None and f.dimension.is_time is not None:
        return f.dimension.is_time
    return f.datatype is not None and f.datatype.value in TEMPORAL


class OssieToSupersetConverter:
    def __init__(self, database_name: str | None = None, database_uri: str | None = None,
                 database_uuid: str | None = None, sql_dialect: str | None = None,
                 dialect_name: str | None = None, joined_datasets: bool = False,
                 roundtrip_metadata: bool = True):
        """
        :param database_name: Superset database the datasets belong to (default ``ossie``).
        :param database_uri: SQLAlchemy URI written into the bundle's database file.
        :param database_uuid: uuid of an existing Superset database to attach to.
        :param sql_dialect: sqlglot dialect to write expressions in (default: from the
            URI scheme; expressions are left as written when unknown).
        :param dialect_name: prefer this ``nonportable_dialects`` entry (e.g. POSTGRES)
            over the portable ``sql``.
        :param joined_datasets: place cross-dataset metrics on generated joined datasets.
        :param roundtrip_metadata: embed the ``extra.ossie`` round-trip block.
        """
        self.db_name_opt, self.db_uri_opt, self.db_uuid_opt = database_name, database_uri, database_uuid
        self.write = sql_dialect or ex.dialect_from_uri(database_uri)
        self.dialect_name = dialect_name.upper() if dialect_name else None
        self.joined = joined_datasets
        self.rt = roundtrip_metadata

    # -- helpers ------------------------------------------------------------------
    def _expr(self, e: OssieExpression, where: str, issues: list[ConverterIssue]) -> str:
        text = portable_sql(e, self.dialect_name)
        names = {str(d.dialect).upper(): d.expression for d in e.nonportable_dialects or []}
        chosen = next((k for k, v in names.items() if v == text), None)
        if not e.sql and chosen not in PORTABLE_DIALECTS and chosen != self.dialect_name:
            issues.append(ConverterIssue(T.DIALECT_UNAVAILABLE, where, f"used {chosen}"))
        return text

    def _out(self, sql: str) -> str:
        """Write a portable expression in the target dialect (unchanged when unknown)."""
        if not self.write:
            return sql
        try:
            return ex.transpile(sql, None, self.write)
        except Exception:  # sqlglot raises several error types for odd SQL; keep the text
            return sql

    def _rt_put(self, target: dict, block: dict) -> None:
        if not self.rt:
            return
        extra = target.get("extra") or {}
        extra = dict(extra)
        extra[RT_KEY] = block
        target["extra"] = extra

    # -- conversion -------------------------------------------------------------------
    def convert(self, doc: OssieSemanticModel) -> ConversionResult[SupersetBundle]:
        issues: list[ConverterIssue] = []
        model_ext = superset_ext(doc)
        bundle = SupersetBundle()
        bundle.metadata = model_ext.get("metadata") or {
            "version": EXPORT_VERSION, "type": "SqlaTable",
            "timestamp": datetime.now(tz=timezone.utc).isoformat()}

        # Databases: reuse those recorded at import unless the caller names one.
        override = any(v is not None for v in (self.db_name_opt, self.db_uri_opt, self.db_uuid_opt))
        stored_dbs = [d for d in model_ext.get("databases", []) if isinstance(d, dict)]
        if stored_dbs and not override:
            for d in stored_dbs:
                bundle.databases[f"databases/{safe_name(d['database_name'])}.yaml"] = d
            default_db = stored_dbs[0]
        else:
            name = self.db_name_opt or "ossie"
            default_db = {
                "database_name": name,
                "sqlalchemy_uri": self.db_uri_opt or DEFAULT_URI,
                "cache_timeout": None, "expose_in_sqllab": True, "allow_run_async": False,
                "allow_ctas": False, "allow_cvas": False, "allow_dml": False, "allow_file_upload": False,
                "extra": {"allows_virtual_table_explore": True},
                "uuid": self.db_uuid_opt or _uuid("database", name),
                "version": EXPORT_VERSION,
            }
            bundle.databases[f"databases/{safe_name(name)}.yaml"] = default_db
        db_by_uuid = {str(d["uuid"]): d for d in bundle.databases.values()}

        fields = {ds.name: {f.name: f for f in ds.fields or []} for ds in doc.datasets}
        model_block = {k: v for k, v in _dump(doc).items() if k not in ("datasets", "metrics")}
        if doc.relationships:
            issues.append(ConverterIssue(T.RELATIONSHIPS_NOT_REPRESENTABLE, doc.name,
                                         f"{len(doc.relationships)} relationship(s) kept in the round-trip block"))

        payloads: dict[str, dict] = {}
        for i, ds in enumerate(doc.datasets):
            payloads[ds.name] = self._dataset(doc, ds, i, fields[ds.name], default_db, issues)

        # Place model-scoped metrics.
        not_exported: list[dict] = []
        joined: dict[str, dict] = {}
        for i, m in enumerate(doc.metrics or []):
            placed = self._place_model_metric(doc, m, i, fields, payloads, joined, default_db, issues)
            if not placed:
                not_exported.append({"index": i, "metric": _dump(m)})
        if self.rt:
            model_block["metrics_not_exported"] = not_exported
            for p in list(payloads.values()) + list(joined.values()):
                p["extra"][RT_KEY]["model"] = model_block

        used_paths: set[str] = set()
        for p in list(payloads.values()) + list(joined.values()):
            db = db_by_uuid.get(str(p["database_uuid"]), default_db)
            base = f"datasets/{safe_name(db['database_name'])}/{safe_name(p['table_name'])}"
            path = base + ".yaml"
            if path in used_paths:
                path = f"{base}_{safe_name(p.get('schema') or 'x')}.yaml"
            used_paths.add(path)
            bundle.datasets[path] = p
        return ConversionResult(bundle, issues)

    def _dataset(self, doc: OssieSemanticModel, ds: OssieDataset, index: int, fmap: dict[str, OssieField],
                 default_db: dict, issues: list[ConverterIssue]) -> dict:
        ext = superset_ext(ds)
        p: dict[str, Any] = {k: v for k, v in ext.items() if not k.startswith("_")}
        if ex.is_simple_source(ds.source):
            catalog, schema, table = ex.split_source(ds.source)
            p["table_name"], p["schema"], p["sql"] = table, schema, None
            if catalog or "catalog" in p:
                p["catalog"] = catalog
        else:
            p["table_name"] = p.get("table_name") or ds.name
            p.setdefault("schema", None)
            p["sql"] = ds.source
        p["description"] = ds.description
        p.setdefault("main_dttm_col", None)
        p.setdefault("default_endpoint", None)
        p.setdefault("offset", 0)
        p.setdefault("cache_timeout", None)
        p.setdefault("params", None)
        p.setdefault("template_params", None)
        p.setdefault("filter_select_enabled", True)
        p.setdefault("fetch_values_predicate", None)
        p.setdefault("extra", None)
        p.setdefault("normalize_columns", False)
        p.setdefault("always_filter_main_dttm", False)
        p.setdefault("uuid", _uuid(doc.name, "dataset", ds.name))
        if self.db_name_opt or self.db_uri_opt or self.db_uuid_opt or "database_uuid" not in p:
            p["database_uuid"] = str(default_db["uuid"])
        p["version"] = EXPORT_VERSION

        p["columns"] = [self._column(doc, ds, f, issues) for f in ds.fields or []]
        for item in ext.get("_unconverted_columns", []):
            p["columns"].insert(min(item["position"], len(p["columns"])), item["payload"])
        if "main_dttm_col" not in ext:
            time_cols = [f.name for f in ds.fields or [] if is_time(f)]
            p["main_dttm_col"] = time_cols[0] if time_cols else None
        p["metrics"] = []
        for m in ds.metrics or []:
            sql = self._expr(m.expression, f"{ds.name}.{m.name}", issues)
            if ex.uses_agg(sql):
                issues.append(ConverterIssue(T.MEASURE_REFERENCE_UNSUPPORTED, f"{ds.name}.{m.name}"))
                continue
            inlined = self._inline_dataset_metric(sql, fmap)
            p["metrics"].append(self._metric(doc, ds.name, m, inlined, "dataset", None))
        for item in ext.get("_unconverted_metrics", []):
            p["metrics"].insert(min(item["position"], len(p["metrics"])), item["payload"])

        ds_block = {k: v for k, v in _dump(ds).items() if k not in ("fields", "metrics")}
        self._rt_put(p, {"version": RT_VERSION, "index": index, "dataset": ds_block,
                         "exported": {"table_name": p["table_name"], "schema": p.get("schema"),
                                      "catalog": p.get("catalog"), "sql": p.get("sql"),
                                      "description": p.get("description")}})
        return p

    def _column(self, doc: OssieSemanticModel, ds: OssieDataset, f: OssieField, issues) -> dict:
        ext = superset_ext(f)
        sql = self._expr(f.expression, f"{ds.name}.{f.name}", issues)
        bare = ex.bare_column(sql)
        c: dict[str, Any] = {k: v for k, v in ext.items() if not k.startswith("_")}
        c["column_name"] = f.name
        if bare is not None and bare == f.name:
            c["expression"] = None
        elif ext.get("_ossie_expression") == sql and "_expression" in ext:
            c["expression"] = ext["_expression"]
        else:
            c["expression"] = self._out(sql)
        c["description"] = f.description
        c["is_dttm"] = is_time(f)
        dtype = f.datatype.value if f.datatype else None
        if "type" in ext and superset_type_to_ossie(ext["type"])[0] == (dtype or superset_type_to_ossie(ext["type"])[0]):
            c["type"] = ext["type"]
        else:
            c["type"] = ossie_type_to_superset(dtype)
        if not ext:
            c |= {"verbose_name": None, "is_active": True, "advanced_data_type": None, "groupby": True,
                  "filterable": True, "python_date_format": None, "extra": None,
                  "uuid": _uuid(doc.name, "dataset", ds.name, "column", f.name)}
        block = {"field": _dump(f),
                 "exported": {"column_name": c["column_name"], "expression": c["expression"],
                              "type": c["type"], "is_dttm": c["is_dttm"], "description": c["description"]}}
        self._rt_put(c, block)
        return c

    def _metric(self, doc: OssieSemanticModel, ds_name: str, m: OssieMetric, sql: str, scope: str,
                index: int | None, name: str | None = None) -> dict:
        ext = superset_ext(m)
        out: dict[str, Any] = {k: v for k, v in ext.items() if not k.startswith("_")}
        out["metric_name"] = ext.get("metric_name") or name or m.name
        if ext.get("_ossie_expression") == portable_sql(m.expression, self.dialect_name) and "_expression" in ext:
            out["expression"] = ext["_expression"]
        else:
            out["expression"] = self._out(sql)
        out["description"] = m.description
        if not ext:
            out |= {"verbose_name": None, "metric_type": None, "d3format": None, "currency": None,
                    "extra": None, "warning_text": None,
                    "uuid": _uuid(doc.name, "dataset", ds_name, "metric", out["metric_name"])}
        block = {"scope": scope, "metric": _dump(m),
                 "exported": {"metric_name": out["metric_name"], "expression": out["expression"],
                              "description": out["description"]}}
        if index is not None:
            block["index"] = index
        self._rt_put(out, block)
        return out

    # -- expression rewriting -----------------------------------------------------------
    def _inline_dataset_metric(self, sql: str, fmap: dict[str, OssieField]) -> str:
        lower = {k.lower(): v for k, v in fmap.items()}

        def fn(col: exp.Column) -> exp.Expression | None:
            if col.table and col.table.lower() == "source":
                return exp.column(col.name, quoted=col.this.quoted)
            if not col.table and col.name.lower() in lower:
                f = lower[col.name.lower()]
                body = ex.parse(portable_sql(f.expression, self.dialect_name))
                if isinstance(body, exp.Column) and not body.table and body.name == col.name:
                    return None
                return body
            return None

        return ex.rewrite_columns(sql, fn)

    def _inline_single_dataset(self, sql: str, ds: str, fmap: dict[str, OssieField]) -> str:
        def fn(col: exp.Column) -> exp.Expression | None:
            if col.table == ds and col.name in fmap:
                return ex.parse(portable_sql(fmap[col.name].expression, self.dialect_name))
            return None

        return ex.rewrite_columns(sql, fn)

    # -- model metrics -----------------------------------------------------------------
    def _graph(self, doc: OssieSemanticModel) -> dict[str, list[tuple[str, list[str], list[str]]]]:
        g: dict[str, list] = {ds.name: [] for ds in doc.datasets}
        for r in doc.relationships or []:
            card = r.cardinality.value if r.cardinality else "ManyToOne"
            if card in ("ManyToOne", "OneToOne"):
                g[r.from_dataset].append((r.to, r.from_columns, r.to_columns))
            if card in ("OneToMany", "OneToOne"):
                g[r.to].append((r.from_dataset, r.to_columns, r.from_columns))
        return g

    def _reachable(self, g, start: str) -> list[tuple[str, str | None, list[str], list[str]]]:
        """BFS over many-to-one edges: [(dataset, joined_from, from_cols, to_cols)]."""
        out = [(start, None, [], [])]
        seen, q = {start}, deque([start])
        while q:
            n = q.popleft()
            for to, fc, tc in g.get(n, []):
                if to not in seen:
                    seen.add(to)
                    out.append((to, n, fc, tc))
                    q.append(to)
        return out

    def _place_model_metric(self, doc, m: OssieMetric, index: int, fields, payloads, joined, default_db,
                            issues) -> bool:
        sql = self._expr(m.expression, m.name, issues)
        if ex.uses_agg(sql):
            issues.append(ConverterIssue(T.MEASURE_REFERENCE_UNSUPPORTED, m.name))
            return False
        try:
            tables = {c.table for c in ex.column_refs(sql) if c.table}
        except Exception:
            tables = set()
        if len(tables) == 1:
            ds = next(iter(tables))
            target = payloads[ds]
            name = self._free_name(target, m.name, issues)
            target["metrics"].append(self._metric(doc, ds, m, self._inline_single_dataset(sql, ds, fields[ds]),
                                                  "model", index, name))
            return True
        if not self.joined:
            issues.append(ConverterIssue(T.CROSS_DATASET_METRIC_DROPPED, m.name,
                                         f"uses {', '.join(sorted(tables))}; kept for round trip"))
            return False
        g = self._graph(doc)
        anchors: set[str] | None = None
        for agg_tables in ex.aggregate_tables(sql):
            cands = {a for a in agg_tables
                     if agg_tables <= {d for d, *_ in self._reachable(g, a)}}
            anchors = cands if anchors is None else anchors & cands
        anchor = next(iter(sorted(anchors)), None) if anchors else None
        if not anchor or not tables <= {d for d, *_ in self._reachable(g, anchor)}:
            issues.append(ConverterIssue(T.CROSS_DATASET_METRIC_DROPPED, m.name,
                                         "its aggregates do not share one anchor dataset; kept for round trip"))
            return False
        if anchor not in joined:
            joined[anchor] = self._joined_dataset(doc, anchor, fields, default_db)
        target = joined[anchor]
        expr = ex.rewrite_columns(sql, lambda c: exp.column(f"{c.table}__{c.name}") if c.table else None)
        name = self._free_name(target, m.name, issues)
        target["metrics"].append(self._metric(doc, f"{anchor}_joined", m, expr, "model", index, name))
        issues.append(ConverterIssue(T.CROSS_DATASET_METRIC_JOINED, m.name, f"on {anchor}_joined"))
        return True

    @staticmethod
    def _free_name(target: dict, name: str, issues) -> str | None:
        taken = {x["metric_name"] for x in target["metrics"]} | {c["column_name"] for c in target["columns"]}
        if name not in taken:
            return None
        new, i = f"{name}_model", 2
        while new in taken:
            new, i = f"{name}_model{i}", i + 1
        issues.append(ConverterIssue(T.METRIC_NAME_COLLISION, name, f"exported as {new}"))
        return new

    def _joined_dataset(self, doc, anchor: str, fields, default_db) -> dict:
        g = self._graph(doc)
        dsmap = {d.name: d for d in doc.datasets}
        sel = exp.select()
        cols = []
        for ds, frm, fc, tc in self._reachable(g, anchor):
            for f in dsmap[ds].fields or []:
                body = ex.parse(portable_sql(f.expression, self.dialect_name)).transform(
                    lambda n, ds=ds: exp.column(n.name, table=ds) if isinstance(n, exp.Column) and not n.table else n)
                sel = sel.select(exp.alias_(body, f"{ds}__{f.name}"))
                cols.append((ds, f))
        sel = sel.from_(exp.alias_(exp.to_table(dsmap[anchor].source), anchor, table=True))
        for ds, frm, fc, tc in self._reachable(g, anchor)[1:]:
            on = exp.and_(*[exp.EQ(this=ex.parse(portable_sql(fields[frm][a].expression, self.dialect_name)).transform(
                lambda n, t=frm: exp.column(n.name, table=t) if isinstance(n, exp.Column) else n),
                expression=ex.parse(portable_sql(fields[ds][b].expression, self.dialect_name)).transform(
                lambda n, t=ds: exp.column(n.name, table=t) if isinstance(n, exp.Column) else n))
                for a, b in zip(fc, tc)])
            sel = sel.join(exp.alias_(exp.to_table(dsmap[ds].source), ds, table=True), on=on, join_type="left")
        name = f"{anchor}_joined"
        columns = []
        for ds, f in cols:
            columns.append({"column_name": f"{ds}__{f.name}", "verbose_name": f"{ds} {f.name}",
                            "is_dttm": is_time(f), "is_active": True,
                            "type": ossie_type_to_superset(f.datatype.value if f.datatype else None),
                            "advanced_data_type": None, "groupby": True, "filterable": True, "expression": None,
                            "description": f.description, "python_date_format": None, "extra": None,
                            "uuid": _uuid(doc.name, "dataset", name, "column", f"{ds}__{f.name}")})
        time_cols = [c["column_name"] for c in columns if c["is_dttm"]]
        p = {"table_name": name, "main_dttm_col": time_cols[0] if time_cols else None,
             "description": f"Generated by ossie-superset: {anchor} joined many-to-one to its related datasets.",
             "default_endpoint": None, "offset": 0, "cache_timeout": None, "schema": None,
             "sql": sel.sql(dialect=self.write, pretty=True), "params": None, "template_params": None,
             "filter_select_enabled": True, "fetch_values_predicate": None,
             "extra": {RT_KEY: {"version": RT_VERSION, "generated": "joined", "anchor": anchor}} if self.rt else None,
             "normalize_columns": False, "always_filter_main_dttm": False,
             "uuid": _uuid(doc.name, "dataset", name), "metrics": [], "columns": columns,
             "version": EXPORT_VERSION, "database_uuid": str(default_db["uuid"])}
        return p
