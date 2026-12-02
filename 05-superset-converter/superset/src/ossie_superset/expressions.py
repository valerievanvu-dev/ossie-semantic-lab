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

"""SQL expression rewriting with sqlglot.

Ossie and Superset resolve names differently:

* An Ossie dataset-scoped metric refers to the dataset's *fields* by bare name,
  and to raw source columns as ``source.column``.
* An Ossie model-scoped metric refers to fields as ``dataset.field``.
* A Superset metric is plain SQL over the dataset's *physical* table (or the
  virtual dataset's query). It cannot refer to calculated columns by name.

So export inlines each field reference as the field's own SQL expression, and
import qualifies any reference that is not a declared field as ``source.column``.
"""

from __future__ import annotations

import re
from typing import Callable

import sqlglot
from sqlglot import exp

JINJA = re.compile(r"{{|{%|{#")
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")


def has_jinja(sql: str | None) -> bool:
    return bool(sql) and bool(JINJA.search(sql))


def parse(sql: str, dialect: str | None = None) -> exp.Expression:
    return sqlglot.parse_one(sql, read=dialect)


def bare_column(sql: str, dialect: str | None = None) -> str | None:
    """The column name when ``sql`` is just one unqualified column reference."""
    try:
        tree = parse(sql, dialect)
    except sqlglot.errors.ParseError:
        return None
    if isinstance(tree, exp.Column) and not tree.table:
        return tree.name
    return None


def quote_ident(name: str) -> str:
    return name if _IDENT.match(name) else '"' + name.replace('"', '""') + '"'


def is_simple_source(source: str) -> bool:
    """True when the source is a table reference (a.b.c), not a query."""
    try:
        tree = parse(source)
    except sqlglot.errors.ParseError:
        return False
    return isinstance(tree, (exp.Column, exp.Dot, exp.Table)) and not tree.find(exp.Select)


def split_source(source: str) -> tuple[str | None, str | None, str]:
    """``catalog.schema.table`` -> (catalog, schema, table)."""
    table = exp.to_table(source)
    return (table.catalog or None, table.db or None, table.name)


def _paren(e: exp.Expression) -> exp.Expression:
    return e if isinstance(e, (exp.Column, exp.Literal, exp.Boolean, exp.Paren, exp.Func)) else exp.paren(e)


def rewrite_columns(sql: str, fn: Callable[[exp.Column], exp.Expression | None], *,
                    read: str | None = None, write: str | None = None) -> str:
    """Apply ``fn`` to every column reference; ``None`` keeps the column unchanged."""
    tree = parse(sql, read)
    changed = False

    def visit(node: exp.Expression) -> exp.Expression:
        nonlocal changed
        if isinstance(node, exp.Column):
            new = fn(node)
            if new is not None:
                changed = True
                return _paren(new.copy())
        return node

    tree = tree.transform(visit)
    if not changed and read == write:
        return sql
    return tree.sql(dialect=write)


def field_expression(sql: str, *, read: str | None = None) -> exp.Expression:
    return parse(sql, read)


def transpile(sql: str, read: str | None, write: str | None) -> str:
    if read == write:
        return sql
    return sqlglot.transpile(sql, read=read, write=write)[0]


def column_refs(sql: str, dialect: str | None = None) -> list[exp.Column]:
    return list(parse(sql, dialect).find_all(exp.Column))


def uses_agg(sql: str) -> bool:
    try:
        tree = parse(sql)
    except sqlglot.errors.ParseError:
        return "AGG(" in sql.upper()
    return any(isinstance(f, exp.Anonymous) and f.name.upper() == "AGG" for f in tree.find_all(exp.Anonymous))


def aggregate_tables(sql: str) -> list[set[str]]:
    """For each top-level aggregate call, the set of dataset qualifiers it uses."""
    tree = parse(sql)
    out: list[set[str]] = []

    def visit(n: exp.Expression) -> None:
        if isinstance(n, (exp.AggFunc, exp.Filter)):
            out.append({c.table for c in n.find_all(exp.Column) if c.table})
            return
        for child in n.iter_expressions():
            visit(child)

    visit(tree)
    return out


SQLALCHEMY_TO_SQLGLOT = {
    "postgresql": "postgres", "postgres": "postgres", "redshift": "redshift", "mysql": "mysql",
    "mariadb": "mysql", "bigquery": "bigquery", "snowflake": "snowflake", "duckdb": "duckdb",
    "trino": "trino", "presto": "presto", "databricks": "databricks", "hive": "hive", "clickhousedb": "clickhouse",
    "clickhouse": "clickhouse", "sqlite": "sqlite", "mssql": "tsql", "oracle": "oracle", "athena": "athena",
    "awsathena": "athena", "druid": "druid", "starrocks": "starrocks", "doris": "doris", "teradatasql": "teradata",
}


def dialect_from_uri(uri: str | None) -> str | None:
    if not uri or "://" not in uri:
        return None
    scheme = uri.split("://", 1)[0].split("+", 1)[0].lower()
    return SQLALCHEMY_TO_SQLGLOT.get(scheme)
