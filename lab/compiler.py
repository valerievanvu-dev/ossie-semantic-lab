"""Compile metric queries against an Ossie model into DuckDB SQL.

A query names metrics, optional dimensions and optional filters, the shape Ossie's
Wide Table Query Interface describes: the caller never writes joins. This is a small
teaching implementation, not a conforming engine. Its one hard promise is
**no fan-out**: each aggregate is computed from the dataset it aggregates (its
*anchor*), following many-to-one joins only, so a row is never double counted.

How it works for ``net_revenue by accounts.region``::

    net_revenue = COALESCE(SUM(...invoices...), 0) - COALESCE(SUM(...refunds...), 0)

1. Split the metric into its aggregate calls: one over invoices, one over refunds.
2. Give each its own CTE, anchored on that dataset, joined many-to-one to the
   datasets it needs (refunds -> invoices -> accounts), grouped by the dimensions.
3. Join the CTEs on the dimension values and evaluate the outer expression.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

import sqlglot
from sqlglot import exp

from lab.model import ModelError, SemanticModel

GRAINS = ("day", "week", "month", "quarter", "year")
OPS = {"=", "!=", "<>", ">", ">=", "<", "<=", "in", "not in", "between", "is null", "is not null", "like"}
READ = "duckdb"   # Ossie's portable SQL parses cleanly with sqlglot's DuckDB reader


@dataclass
class Dimension:
    ref: str                  # dataset.field
    grain: str | None = None

    @classmethod
    def parse(cls, text: str) -> "Dimension":
        ref, _, grain = text.partition(":")
        grain = grain.strip().lower() or None
        if grain and grain not in GRAINS:
            raise ModelError(f"unknown time grain {grain!r}; use one of {', '.join(GRAINS)}")
        return cls(ref.strip(), grain)

    @property
    def dataset(self) -> str:
        return self.ref.split(".", 1)[0]

    @property
    def alias(self) -> str:
        return self.ref.replace(".", "__") + (f"__{self.grain}" if self.grain else "")


@dataclass
class Filter:
    field: str
    op: str
    value: Any = None

    @classmethod
    def from_any(cls, f: "Filter | dict") -> "Filter":
        if isinstance(f, Filter):
            return f
        op = str(f.get("op", "=")).lower().strip()
        if op not in OPS:
            raise ModelError(f"unsupported filter operator {op!r}; use one of {sorted(OPS)}")
        return cls(f["field"], op, f.get("value"))

    @property
    def dataset(self) -> str:
        return self.field.split(".", 1)[0]


@dataclass
class CompiledQuery:
    sql: str
    columns: list[str] = field(default_factory=list)


def _lit(v: Any) -> exp.Expression:
    if v is None:
        return exp.Null()
    if isinstance(v, bool):
        return exp.Boolean(this=v)
    if isinstance(v, (int, float)):
        return exp.Literal.number(v)
    s = str(v)
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", s):
        return exp.cast(exp.Literal.string(s), "DATE")
    return exp.Literal.string(s)


class Compiler:
    def __init__(self, model: SemanticModel):
        self.m = model

    # -- expressions -------------------------------------------------------------
    def field_sql(self, ref: str) -> exp.Expression:
        """A field's expression with its source columns qualified by the dataset alias."""
        ds = ref.split(".", 1)[0]
        tree = sqlglot.parse_one(self.m.field(ref).expression.sql, read=READ)

        def qualify(node: exp.Expression) -> exp.Expression:
            if isinstance(node, exp.Column) and not node.table:
                return exp.column(node.name, table=ds, quoted=False)
            return node

        tree = tree.transform(qualify)
        return tree if isinstance(tree, (exp.Column, exp.Literal, exp.Boolean)) else exp.paren(tree, copy=False)

    def _metric_tree(self, name: str) -> exp.Expression:
        info = self.m.metric(name)
        tree = sqlglot.parse_one(info.sql, read=READ)
        if info.dataset:  # dataset-scoped: single-part names are fields of that dataset
            def qualify(node: exp.Expression) -> exp.Expression:
                if isinstance(node, exp.Column):
                    if not node.table:
                        return exp.column(node.name, table=info.dataset)
                    if node.table.lower() == "source":
                        raise ModelError(f"{name}: source.column references are not supported by this compiler")
                return node
            tree = tree.transform(qualify)
        return tree

    def _expand_fields(self, node: exp.Expression) -> exp.Expression:
        """Replace every dataset.field reference with the field's qualified expression."""
        def repl(n: exp.Expression) -> exp.Expression:
            if isinstance(n, exp.Column) and n.table:
                return self.field_sql(f"{n.table}.{n.name}")
            return n
        return node.transform(repl)

    @staticmethod
    def _top_aggregates(tree: exp.Expression) -> list[exp.Expression]:
        """Aggregate calls not nested inside another aggregate. FILTER wraps its aggregate."""
        found: list[exp.Expression] = []

        def visit(n: exp.Expression) -> None:
            if isinstance(n, exp.Filter) or isinstance(n, exp.AggFunc):
                found.append(n)
                return
            for child in n.iter_expressions():
                visit(child)

        visit(tree)
        return found

    # -- planning ------------------------------------------------------------------
    def _anchor(self, used: set[str], required: set[str], what: str) -> str:
        candidates = [d for d in sorted(used) if all(self.m.reaches(d, r) for r in used | required)]
        if not candidates:
            needed = ", ".join(sorted(used | required))
            raise ModelError(f"{what} cannot be computed together with the requested dimensions/filters: "
                             f"no dataset reaches all of [{needed}] through many-to-one joins")
        # Prefer the dataset the others hang off: the one that reaches the most datasets.
        return max(candidates, key=lambda d: sum(self.m.reaches(d, x) for x in self.m.datasets))

    def _from_clause(self, anchor: str, needed: set[str]) -> exp.Select:
        sel = exp.select().from_(exp.alias_(exp.to_table(self.m.datasets[anchor].source), anchor, table=True))
        joined = {anchor}
        for target in sorted(needed - {anchor}):
            for frm, edge in self.m.join_path(anchor, target):
                if edge.to in joined:
                    continue
                on = exp.and_(*[
                    exp.EQ(this=self.field_sql(f"{frm}.{fc}"), expression=self.field_sql(f"{edge.to}.{tc}"))
                    for fc, tc in zip(edge.from_cols, edge.to_cols)
                ])
                sel = sel.join(exp.alias_(exp.to_table(self.m.datasets[edge.to].source), edge.to, table=True),
                               on=on, join_type="left")
                joined.add(edge.to)
        return sel

    def _dim_sql(self, d: Dimension) -> exp.Expression:
        base = self.field_sql(d.ref)
        if d.grain:
            return exp.cast(exp.func("DATE_TRUNC", exp.Literal.string(d.grain), base), "DATE")
        return base

    def _filter_sql(self, f: Filter) -> exp.Expression:
        col = self.field_sql(f.field)
        op, v = f.op, f.value
        if op in ("=",):
            return exp.EQ(this=col, expression=_lit(v))
        if op in ("!=", "<>"):
            return exp.NEQ(this=col, expression=_lit(v))
        if op == ">":
            return exp.GT(this=col, expression=_lit(v))
        if op == ">=":
            return exp.GTE(this=col, expression=_lit(v))
        if op == "<":
            return exp.LT(this=col, expression=_lit(v))
        if op == "<=":
            return exp.LTE(this=col, expression=_lit(v))
        if op == "like":
            return exp.Like(this=col, expression=_lit(v))
        if op in ("in", "not in"):
            vals = v if isinstance(v, (list, tuple)) else [v]
            node = exp.In(this=col, expressions=[_lit(x) for x in vals])
            return exp.Not(this=node) if op == "not in" else node
        if op == "between":
            lo, hi = v
            return exp.Between(this=col, low=_lit(lo), high=_lit(hi))
        if op == "is null":
            return exp.Is(this=col, expression=exp.Null())
        if op == "is not null":
            return exp.Not(this=exp.Is(this=col, expression=exp.Null()))
        raise ModelError(f"unsupported operator {op}")

    # -- public ----------------------------------------------------------------------
    def compile(self, metrics: list[str], dimensions: list[str] | None = None,
                filters: list[dict | Filter] | None = None, order_by: list[str] | None = None,
                limit: int | None = None) -> CompiledQuery:
        if not metrics:
            raise ModelError("ask for at least one metric")
        dims = [Dimension.parse(d) for d in dimensions or []]
        for d in dims:
            self.m.field(d.ref)
        flts = [Filter.from_any(f) for f in filters or []]
        for f in flts:
            self.m.field(f.field)
        required = {d.dataset for d in dims} | {f.dataset for f in flts}

        ctes: list[tuple[str, exp.Select]] = []
        outer_exprs: list[tuple[str, exp.Expression]] = []
        for mname in metrics:
            tree = self._metric_tree(mname)
            aggs = self._top_aggregates(tree)
            if not aggs:
                raise ModelError(f"metric {mname} has no aggregate")
            replacements: list[tuple[exp.Expression, exp.Expression]] = []
            for agg in aggs:
                used = {c.table for c in agg.find_all(exp.Column) if c.table}
                if not used:
                    raise ModelError(f"{mname}: aggregate {agg.sql()} references no dataset")
                anchor = self._anchor(used, required, f"metric {mname}")
                cte_name = f"agg_{len(ctes) + 1}"
                sel = self._from_clause(anchor, used | required)
                for d in dims:
                    sel = sel.select(exp.alias_(self._dim_sql(d), d.alias))
                sel = sel.select(exp.alias_(self._expand_fields(agg.copy()), "value"))
                for f in flts:
                    sel = sel.where(self._filter_sql(f))
                if dims:
                    sel = sel.group_by(*[exp.Literal.number(i + 1) for i in range(len(dims))])
                ctes.append((cte_name, sel))
                replacements.append((agg, exp.column("value", table=cte_name)))
            for agg, new in replacements:
                if agg is tree:
                    tree = new
                else:
                    agg.replace(new)
            outer_exprs.append((mname.replace(".", "__"), tree))

        cte_names = [c[0] for c in ctes]
        if dims:
            keys = exp.union(*[exp.select(*[exp.column(d.alias) for d in dims]).from_(n) for n in cte_names],
                             distinct=True) if len(cte_names) > 1 else \
                exp.select(*[exp.column(d.alias) for d in dims]).from_(cte_names[0])
            ctes.append(("dim_keys", keys))
            final = exp.select(*[exp.column(d.alias, table="dim_keys") for d in dims]).from_("dim_keys")
            for n in cte_names:
                on = exp.and_(*[exp.NullSafeEQ(this=exp.column(d.alias, table="dim_keys"),
                                               expression=exp.column(d.alias, table=n)) for d in dims])
                final = final.join(n, on=on, join_type="left")
        else:
            final = exp.select().from_(cte_names[0])
            for n in cte_names[1:]:
                final = final.join(n, join_type="cross")
        for alias, e in outer_exprs:
            final = final.select(exp.alias_(e, alias))
        for name, sel in ctes:
            final = final.with_(name, as_=sel)

        cols = [d.alias for d in dims] + [a for a, _ in outer_exprs]
        if order_by:
            for o in order_by:
                desc = o.startswith("-")
                key = o.lstrip("-").replace(".", "__").replace(":", "__")
                if key not in cols:
                    raise ModelError(f"cannot order by {o!r}; choose one of {cols}")
                final = final.order_by(exp.Ordered(this=exp.column(key), desc=desc))
        elif dims:
            final = final.order_by(*[exp.column(d.alias) for d in dims])
        if limit:
            final = final.limit(int(limit))
        return CompiledQuery(final.sql(dialect="duckdb", pretty=True), cols)
