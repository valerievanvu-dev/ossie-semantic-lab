"""Validate an Ossie semantic model in three passes.

1. **Schema**: the document matches the official Ossie JSON schema
   (``vendor/ossie/ossie-schema.json``, copied from apache/ossie).
2. **SDK**: the official ``apache-ossie`` Python SDK loads it (stricter typing,
   duplicate-key detection).
3. **Semantics** (this repo's own checks, following the rules in the spec's
   "Metric Scoping" and "Name Resolution" sections): names are unique, keys and
   relationships point at declared fields, metric expressions parse and refer
   only to things they are allowed to, fields don't aggregate, and metrics do.

Optional ``--report`` prints how well the model is documented for AI consumers.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path

import jsonschema
import sqlglot
import yaml
from sqlglot import exp

from lab.model import DEFAULT_MODEL, REPO_ROOT, SemanticModel

SCHEMA_PATH = REPO_ROOT / "vendor" / "ossie" / "ossie-schema.json"


@dataclass
class Finding:
    level: str   # "error" or "warning"
    where: str
    message: str

    def __str__(self) -> str:
        return f"  [{self.level.upper()}] {self.where}: {self.message}"


def _parse(sql: str) -> exp.Expression:
    return sqlglot.parse_one(sql, read="duckdb")


def _has_aggregate(node: exp.Expression) -> bool:
    return any(isinstance(n, exp.AggFunc) for n in node.walk())


def check_schema(raw: dict) -> list[Finding]:
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    validator = jsonschema.Draft202012Validator(schema)
    return [Finding("error", "/" + "/".join(str(p) for p in e.absolute_path) or "/", e.message)
            for e in sorted(validator.iter_errors(raw), key=lambda e: list(e.absolute_path))]


def check_semantics(m: SemanticModel) -> list[Finding]:
    out: list[Finding] = []
    seen_ds: set[str] = set()
    for ds in m.doc.datasets:
        if ds.name.lower() in seen_ds:
            out.append(Finding("error", ds.name, "duplicate dataset name"))
        seen_ds.add(ds.name.lower())
        names = [f.name.lower() for f in ds.fields or []] + [x.name.lower() for x in ds.metrics or []]
        dupes = {n for n in names if names.count(n) > 1}
        for n in sorted(dupes):
            out.append(Finding("error", ds.name, f"{n!r} is declared more than once (fields and "
                                                 "dataset metrics share one namespace)"))
        declared = {f.name.lower() for f in ds.fields or []}
        for key in [ds.primary_key or []] + list(ds.unique_keys or []):
            for col in key:
                if col.lower() not in declared:
                    out.append(Finding("error", f"{ds.name}.primary_key", f"{col!r} is not a declared field"))
        for f in ds.fields or []:
            where = f"{ds.name}.{f.name}"
            try:
                tree = _parse(f.expression.sql)
            except sqlglot.errors.ParseError as e:
                out.append(Finding("error", where, f"expression does not parse: {e}"))
                continue
            if _has_aggregate(tree):
                out.append(Finding("error", where, "field expressions must be row-level (no aggregates)"))
            for col in tree.find_all(exp.Column):
                if col.table:
                    out.append(Finding("error", where, f"{col.sql()} is qualified; field expressions "
                                                       "refer to their own source columns only"))
        for met in ds.metrics or []:
            where = f"{ds.name}.{met.name}"
            try:
                tree = _parse(met.expression.sql)
            except sqlglot.errors.ParseError as e:
                out.append(Finding("error", where, f"expression does not parse: {e}"))
                continue
            if not _has_aggregate(tree):
                out.append(Finding("warning", where, "metric has no aggregate function"))
            for col in tree.find_all(exp.Column):
                if col.table and col.table.lower() != "source":
                    out.append(Finding("error", where, f"{col.sql()}: a dataset-scoped metric may only use its "
                                                       "own fields (single-part) or source.column"))
                elif not col.table and col.name.lower() not in declared:
                    out.append(Finding("error", where, f"{col.name!r} is not a declared field of {ds.name}"))

    for rel in m.doc.relationships or []:
        if len(rel.from_columns) != len(rel.to_columns):
            out.append(Finding("error", rel.name, "from_columns and to_columns differ in length"))
        for ds_name, cols in [(rel.from_dataset, rel.from_columns), (rel.to, rel.to_columns)]:
            if ds_name not in m.datasets:
                out.append(Finding("error", rel.name, f"unknown dataset {ds_name!r}"))
                continue
            for c in cols:
                if f"{ds_name}.{c}" not in m.fields:
                    out.append(Finding("error", rel.name, f"{ds_name}.{c} is not a declared field"))

    for met in m.doc.metrics or []:
        where = f"metrics.{met.name}"
        try:
            tree = _parse(met.expression.sql)
        except sqlglot.errors.ParseError as e:
            out.append(Finding("error", where, f"expression does not parse: {e}"))
            continue
        if not _has_aggregate(tree):
            out.append(Finding("warning", where, "metric has no aggregate function"))
        used: set[str] = set()
        for col in tree.find_all(exp.Column):
            ref = f"{col.table}.{col.name}"
            if not col.table:
                out.append(Finding("error", where, f"{col.name!r} must be written dataset.field in a model metric"))
            elif ref not in m.fields:
                out.append(Finding("error", where, f"{ref} is not a declared field"))
            else:
                used.add(col.table)
        # Every pair of datasets the metric touches must be joinable without fan-out.
        if len(used) > 1 and not any(all(m.reaches(a, b) for b in used) for a in used) and not _split_ok(m, tree):
            out.append(Finding("warning", where, f"no single dataset reaches {sorted(used)} via many-to-one joins"))
    return out


def _split_ok(m: SemanticModel, tree: exp.Expression) -> bool:
    """True when each aggregate on its own has an anchor (e.g. net_revenue)."""
    for agg in tree.find_all(exp.AggFunc):
        tables = {c.table for c in agg.find_all(exp.Column) if c.table}
        if tables and not any(all(m.reaches(a, b) for b in tables) for a in tables):
            return False
    return True


def ai_report(m: SemanticModel) -> str:
    lines = ["AI-readiness report"]
    f_total = len(m.fields)
    f_desc = sum(1 for f in m.fields.values() if f.description)
    f_syn = sum(1 for f in m.fields.values() if f.ai_context)
    mets = list(m.metrics.values())
    m_desc = sum(1 for x in mets if x.metric.description)
    m_syn = sum(1 for x in mets if x.metric.ai_context)
    ds_ctx = sum(1 for d in m.datasets.values() if d.description)
    lines.append(f"  model ai_context instructions : {'yes' if m.doc.ai_context else 'NO'}")
    lines.append(f"  datasets with descriptions    : {ds_ctx}/{len(m.datasets)}")
    lines.append(f"  fields with descriptions      : {f_desc}/{f_total}")
    lines.append(f"  fields with ai_context        : {f_syn}/{f_total}")
    lines.append(f"  metrics with descriptions     : {m_desc}/{len(mets)}")
    lines.append(f"  metrics with ai_context       : {m_syn}/{len(mets)}")
    missing = [x.name for x in mets if not x.metric.ai_context]
    if missing:
        lines.append(f"  metrics an agent may not find by synonym: {', '.join(missing)}")
    return "\n".join(lines)


def validate(path: Path) -> tuple[list[Finding], SemanticModel | None]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) if path.suffix != ".json" \
        else json.loads(path.read_text(encoding="utf-8"))
    findings = check_schema(raw)
    if findings:
        return findings, None
    try:
        model = SemanticModel.load(path)
    except Exception as e:  # the SDK raises pydantic.ValidationError or ValueError
        return [Finding("error", "sdk", str(e))], None
    return check_semantics(model), model


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Validate an Apache Ossie semantic model.")
    p.add_argument("files", nargs="*", type=Path, default=[DEFAULT_MODEL])
    p.add_argument("--report", action="store_true", help="print an AI-readiness report")
    p.add_argument("--strict", action="store_true", help="treat warnings as errors")
    args = p.parse_args(argv)
    failed = False
    for path in args.files:
        findings, model = validate(path)
        errors = [f for f in findings if f.level == "error" or args.strict]
        status = "FAIL" if errors else "OK"
        print(f"{status}  {path}")
        if model is not None:
            print(f"  {len(model.datasets)} datasets, {len(model.fields)} fields, "
                  f"{len(model.doc.relationships or [])} relationships, {len(model.metrics)} metrics")
        for f in findings:
            print(f)
        if model is not None and args.report:
            print(ai_report(model))
        failed |= bool(errors)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
