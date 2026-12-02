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

"""Import: Superset dataset bundle -> Apache Ossie semantic model.

Mapping
-------
dataset          -> Ossie dataset named by ``table_name`` (schema-qualified on a clash).
                    A physical dataset's source is ``catalog.schema.table``; a virtual
                    dataset's source is its SQL.
column           -> field. A physical column's expression is the column name; a
                    calculated column's expression is its SQL. ``is_dttm`` sets
                    ``dimension.is_time`` when the data type does not already imply it.
metric           -> dataset-scoped metric. Superset metrics are SQL over physical
                    columns, so a reference that is not a declared plain field becomes
                    ``source.column``, as Ossie's name-resolution rules require.
everything else  -> ``nonportable_extensions`` (vendor ``SUPERSET``), so exporting the
                    model again restores the bundle.

A bundle that this converter exported from Ossie carries an ``extra.ossie`` block on
each element. When the element is unchanged since export, import restores the
original Ossie element exactly; when it was edited in Superset, the Superset version
wins and the Ossie-only properties (ai_context, labels) are carried over.
"""

from __future__ import annotations

import copy
from typing import Any

from ossie import OssieSemanticModel
from sqlglot import exp

from ossie_superset import expressions as ex
from ossie_superset.bundle import SupersetBundle
from ossie_superset.converter_issues import (ConversionError, ConversionResult, ConverterIssue,
                                             ConverterIssueType as T)
from ossie_superset.ossie_to_superset import RT_KEY, VENDOR
from ossie_superset.types_map import TEMPORAL, superset_type_to_ossie

OSSIE_VERSION = "0.3.0.dev0"
DATASET_REPRESENTED = {"columns", "metrics", "description", "version"}
COLUMN_REPRESENTED = {"column_name", "expression", "description", "is_dttm"}
METRIC_REPRESENTED = {"metric_name", "expression", "description"}


def _split_extra(payload: dict) -> tuple[dict | None, Any]:
    """Return (round-trip block, the rest of ``extra``)."""
    extra = payload.get("extra")
    if not isinstance(extra, dict) or RT_KEY not in extra:
        return None, extra
    rest = {k: v for k, v in extra.items() if k != RT_KEY}
    return extra[RT_KEY], (rest or None)


def _ext(data: dict) -> list[dict]:
    return [{"vendor_name": VENDOR, "data": data}] if data else []


def _merge_ext(existing: list[dict] | None, data: dict) -> list[dict] | None:
    out = [e for e in existing or [] if e.get("vendor_name", "").upper() != VENDOR] + _ext(data)
    return out or None


class SupersetToOssieConverter:
    def __init__(self, model_name: str = "superset_model", sql_dialect: str | None = None,
                 description: str | None = None):
        """
        :param model_name: Ossie model name when the bundle does not carry one.
        :param sql_dialect: sqlglot dialect the Superset SQL is written in (default:
            from each database's SQLAlchemy URI).
        """
        self.model_name = model_name
        self.dialect = sql_dialect
        self.description = description

    def convert(self, bundle: SupersetBundle) -> ConversionResult[OssieSemanticModel]:
        issues: list[ConverterIssue] = []
        if not bundle.datasets:
            raise ConversionError("the bundle has no datasets")
        for rel in bundle.ignored:
            issues.append(ConverterIssue(T.ASSET_IGNORED, rel))
        dbs = bundle.database_by_uuid()

        model_rt: dict | None = None
        datasets: list[tuple[int, dict]] = []
        model_metrics: list[tuple[int, dict]] = []
        names: set[str] = set()
        native = False

        entries = sorted(bundle.datasets.items(), key=lambda kv: kv[0])
        for order, (rel, p) in enumerate(entries):
            rt, _ = _split_extra(p)
            if rt and rt.get("model") and model_rt is None:
                model_rt = rt["model"]
            if rt and rt.get("generated") == "joined":
                for m in p.get("metrics") or []:
                    mrt, _ = _split_extra(m)
                    if mrt and mrt.get("scope") == "model":
                        model_metrics.append(self._model_metric(m, mrt, p, issues))
                continue
            dialect = self.dialect or ex.dialect_from_uri(dbs.get(str(p.get("database_uuid")), {}).get("sqlalchemy_uri"))
            ds, mms, was_native = self._dataset(p, rt, names, dialect, issues)
            native |= was_native
            datasets.append((rt.get("index", 10_000 + order) if rt else 10_000 + order, ds))
            model_metrics.extend(mms)

        datasets.sort(key=lambda t: t[0])
        doc: dict[str, Any] = {"version": OSSIE_VERSION}
        if model_rt:
            doc |= {k: copy.deepcopy(v) for k, v in model_rt.items() if k != "metrics_not_exported"}
            for item in model_rt.get("metrics_not_exported", []):
                model_metrics.append((item["index"], item["metric"]))
        else:
            doc["name"] = self.model_name
            if self.description:
                doc["description"] = self.description
        doc["version"] = OSSIE_VERSION
        doc["datasets"] = [d for _, d in datasets]
        model_metrics.sort(key=lambda t: t[0])
        if model_metrics:
            doc["metrics"] = [m for _, m in model_metrics]
        if native or not model_rt:
            sup = {"version": 1, "databases": [self._clean_db(d) for d in bundle.databases.values()]}
            if bundle.metadata:
                sup["metadata"] = bundle.metadata
            doc["nonportable_extensions"] = _merge_ext(doc.get("nonportable_extensions"), sup)
        return ConversionResult(OssieSemanticModel.model_validate(doc), issues)

    @staticmethod
    def _clean_db(d: dict) -> dict:
        # Never carry credentials: Superset already masks the password in exports.
        return {k: v for k, v in d.items() if k not in ("password", "encrypted_extra")}

    # -- datasets ---------------------------------------------------------------------
    def _dataset(self, p: dict, rt: dict | None, names: set[str], dialect: str | None,
                 issues: list[ConverterIssue]) -> tuple[dict, list[tuple[int, dict]], bool]:
        table = p["table_name"]
        sql = p.get("sql")
        source = sql if sql else ".".join(x for x in (p.get("catalog"), p.get("schema"), table) if x)
        unchanged = bool(rt) and rt.get("exported") == {
            "table_name": table, "schema": p.get("schema"), "catalog": p.get("catalog"),
            "sql": sql, "description": p.get("description")}

        if unchanged:
            ds = copy.deepcopy(rt["dataset"])
            name = ds["name"]
        else:
            name = rt["dataset"]["name"] if rt else table
            if name.lower() in names:
                qualified = f"{p.get('schema') or 'virtual'}__{table}"
                issues.append(ConverterIssue(T.DATASET_NAME_COLLISION, table, f"imported as {qualified}"))
                name = qualified
            ds = {"name": name, "source": source}
            if p.get("description"):
                ds["description"] = p["description"]
            if rt:
                issues.append(ConverterIssue(T.EDITED_IN_SUPERSET, name, "dataset"))
                for k in ("ai_context", "primary_key", "unique_keys"):
                    if k in rt["dataset"]:
                        ds[k] = copy.deepcopy(rt["dataset"][k])
            if ex.has_jinja(sql):
                issues.append(ConverterIssue(T.TEMPLATED_SQL, name, "virtual dataset SQL kept as the source"))
        names.add(name.lower())

        native = rt is None
        skipped_cols: list[dict] = []
        skipped_mets: list[dict] = []

        fields, plain = [], set()
        taken: set[str] = set()
        for pos, c in enumerate(p.get("columns") or []):
            f = self._field(c, name, dialect, issues)
            if f is None:
                skipped_cols.append({"position": pos, "payload": c})
                continue
            fields.append(f)
            taken.add(f["name"].lower())
            if f.get("expression", {}).get("sql") == ex.quote_ident(f["name"]):
                plain.add(f["name"].lower())
        if fields:
            ds["fields"] = fields

        metrics, model_metrics = [], []
        for pos, m in enumerate(p.get("metrics") or []):
            mrt, _ = _split_extra(m)
            if mrt and mrt.get("scope") == "model":
                model_metrics.append(self._model_metric(m, mrt, p, issues))
                continue
            om = self._metric(m, mrt, name, plain, taken, dialect, issues)
            if om:
                metrics.append(om)
                taken.add(om["name"].lower())
            else:
                skipped_mets.append({"position": pos, "payload": m})
        if metrics:
            ds["metrics"] = metrics
        elif "metrics" in ds and not metrics:
            ds.pop("metrics")

        if native:
            # Everything Superset-only, plus columns and metrics that have no Ossie form,
            # so that exporting again restores the dataset.
            sup = {k: v for k, v in p.items() if k not in DATASET_REPRESENTED}
            _, rest = _split_extra(p)
            sup["extra"] = rest
            if skipped_cols:
                sup["_unconverted_columns"] = skipped_cols
            if skipped_mets:
                sup["_unconverted_metrics"] = skipped_mets
            ds["nonportable_extensions"] = _merge_ext(ds.get("nonportable_extensions"), sup)
        return ds, model_metrics, native

    # -- columns -----------------------------------------------------------------------
    def _field(self, c: dict, ds_name: str, dialect: str | None, issues) -> dict | None:
        rt, rest_extra = _split_extra(c)
        name = c["column_name"]
        if c.get("is_active") is False and rt is None:
            issues.append(ConverterIssue(T.INACTIVE_COLUMN_SKIPPED, f"{ds_name}.{name}"))
            return None
        if rt and rt.get("exported") == {"column_name": name, "expression": c.get("expression"),
                                         "type": c.get("type"), "is_dttm": c.get("is_dttm"),
                                         "description": c.get("description")}:
            return copy.deepcopy(rt["field"])
        expr_text = c.get("expression")
        if ex.has_jinja(expr_text):
            issues.append(ConverterIssue(T.TEMPLATED_SQL, f"{ds_name}.{name}", "column skipped"))
            return None
        f: dict[str, Any] = {"name": name}
        ossie_expr = expr_text.strip() if expr_text else ex.quote_ident(name)
        f["expression"] = {"sql": ossie_expr}
        dtype, portable = superset_type_to_ossie(c.get("type"))
        if not portable:
            issues.append(ConverterIssue(T.TYPE_NOT_PORTABLE, f"{ds_name}.{name}", str(c.get("type"))))
        if dtype:
            f["datatype"] = dtype
        implied = dtype in TEMPORAL
        if bool(c.get("is_dttm")) != implied:
            f["dimension"] = {"is_time": bool(c.get("is_dttm"))}
        if c.get("description"):
            f["description"] = c["description"]
        if rt:
            issues.append(ConverterIssue(T.EDITED_IN_SUPERSET, f"{ds_name}.{name}", "column"))
            for k in ("ai_context", "label"):
                if k in rt["field"]:
                    f[k] = copy.deepcopy(rt["field"][k])
            if rt["field"].get("nonportable_extensions"):
                f["nonportable_extensions"] = copy.deepcopy(rt["field"]["nonportable_extensions"])
        else:
            sup = {k: v for k, v in c.items() if k not in COLUMN_REPRESENTED}
            sup["extra"] = rest_extra
            if expr_text:
                sup["_expression"], sup["_ossie_expression"] = expr_text, ossie_expr
            f["nonportable_extensions"] = _ext(sup)
        return f

    # -- metrics -----------------------------------------------------------------------
    def _qualify(self, sql: str, plain: set[str], dialect: str | None, where: str, issues) -> str:
        """Superset metric SQL -> Ossie dataset-scoped metric SQL."""
        def fn(col: exp.Column) -> exp.Expression | None:
            if not col.table and col.name.lower() in plain:
                return None
            return exp.column(col.name, table="source", quoted=col.this.quoted)
        try:
            return ex.rewrite_columns(sql, fn, read=dialect, write=dialect)
        except Exception:  # sqlglot raises several error types on SQL it cannot parse
            issues.append(ConverterIssue(T.EXPRESSION_UNPARSED, where))
            return sql

    def _metric(self, m: dict, rt: dict | None, ds_name: str, plain: set[str], taken: set[str],
                dialect: str | None, issues) -> dict | None:
        name = m["metric_name"]
        where = f"{ds_name}.{name}"
        _, rest_extra = _split_extra(m)
        if rt and rt.get("exported") == {"metric_name": name, "expression": m.get("expression"),
                                         "description": m.get("description")}:
            return copy.deepcopy(rt["metric"])
        if ex.has_jinja(m.get("expression")):
            issues.append(ConverterIssue(T.TEMPLATED_SQL, where, "metric skipped"))
            return None
        out_name = rt["metric"]["name"] if rt else name
        if out_name.lower() in taken:
            new = f"{out_name}_metric"
            issues.append(ConverterIssue(T.METRIC_NAME_COLLISION, where, f"imported as {new}"))
            out_name = new
        sql = self._qualify(m["expression"], plain, dialect, where, issues)
        om: dict[str, Any] = {"name": out_name, "expression": {"sql": sql}}
        if m.get("description"):
            om["description"] = m["description"]
        if rt:
            issues.append(ConverterIssue(T.EDITED_IN_SUPERSET, where, "metric"))
            for k in ("ai_context", "datatype", "nonportable_extensions"):
                if k in rt["metric"]:
                    om[k] = copy.deepcopy(rt["metric"][k])
        else:
            sup = {k: v for k, v in m.items() if k not in METRIC_REPRESENTED}
            sup["extra"] = rest_extra
            if out_name != name:
                sup["metric_name"] = name
            sup["_expression"], sup["_ossie_expression"] = m["expression"], sql
            om["nonportable_extensions"] = _ext(sup)
        return om

    def _model_metric(self, m: dict, rt: dict, p: dict, issues) -> tuple[int, dict]:
        idx = rt.get("index", 0)
        if rt.get("exported") == {"metric_name": m["metric_name"], "expression": m.get("expression"),
                                  "description": m.get("description")}:
            return idx, copy.deepcopy(rt["metric"])
        # Edited in Superset: the new SQL is over this dataset's columns, so it can no
        # longer be trusted as the cross-dataset formula. Keep the original formula and
        # report the edit for a human to reconcile.
        issues.append(ConverterIssue(T.EDITED_IN_SUPERSET, rt["metric"]["name"],
                                     f"model metric edited on {p['table_name']}; original formula kept"))
        return idx, copy.deepcopy(rt["metric"])
