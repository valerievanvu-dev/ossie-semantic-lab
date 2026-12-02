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

"""Exported metrics compute the same numbers as the Ossie definitions.

Structure checks can pass while the meaning changes (a field inlined without
parentheses, a join that fans out). These tests run every exported Superset metric
in DuckDB the way Superset queries a dataset, ``SELECT <metric> FROM <table>`` or
``FROM (<sql>) AS virtual_table``, and compare with hand-computed expected values.
"""

from __future__ import annotations

import pytest
from ossie import OssieSemanticModel

from ossie_superset import OssieToSupersetConverter

duckdb = pytest.importorskip("duckdb")

MODEL = """
version: "0.3.0.dev0"
name: shop
datasets:
  - name: orders
    source: main.orders
    fields:
      - {name: order_id, expression: {sql: order_id}}
      - {name: customer_id, expression: {sql: cust_id}}
      - {name: status, expression: {sql: status}}
      - {name: net_amount, expression: {sql: amount - discount}}
    metrics:
      - {name: total_net, expression: {sql: SUM(net_amount)}}
      - {name: gross, expression: {sql: SUM(source.amount)}}
      - {name: complete_orders, expression: {sql: "COUNT(*) FILTER (WHERE status = 'complete')"}}
  - name: customers
    source: main.customers
    fields:
      - {name: id, expression: {sql: id}}
      - {name: region, expression: {sql: region}}
      - {name: is_test, expression: {sql: is_test}}
relationships:
  - {name: o_c, from: orders, to: customers, from_columns: [customer_id], to_columns: [id]}
metrics:
  - name: avg_net
    expression: {sql: AVG(orders.net_amount)}
  - name: real_net
    expression: {sql: SUM(CASE WHEN NOT customers.is_test THEN orders.net_amount END)}
  - name: emea_customers_with_orders
    expression: {sql: "COUNT(DISTINCT CASE WHEN customers.region = 'EMEA' THEN orders.customer_id END)"}
"""

EXPECTED = {
    "total_net": 360.0, "gross": 400.0, "complete_orders": 3, "avg_net": 90.0,
    # orders 1-3 belong to real customers (net 90 + 50 + 120); order 4 is a test customer
    "real_net": 260.0,
    # customers 1 and 3 are in EMEA and both have orders
    "emea_customers_with_orders": 2,
}


@pytest.fixture
def con():
    c = duckdb.connect()
    c.execute("CREATE TABLE orders (order_id INT, cust_id INT, status VARCHAR, amount DECIMAL(10,2), discount DECIMAL(10,2))")
    c.execute("INSERT INTO orders VALUES (1, 1, 'complete', 100, 10), (2, 1, 'complete', 50, 0),"
              " (3, 2, 'open', 150, 30), (4, 3, 'complete', 100, 0)")
    c.execute("CREATE TABLE customers (id INT, region VARCHAR, is_test BOOLEAN)")
    c.execute("INSERT INTO customers VALUES (1, 'EMEA', false), (2, 'APAC', false), (3, 'EMEA', true)")
    return c


@pytest.mark.parametrize("joined", [False, True])
def test_exported_metrics_compute_expected_values(con, joined):
    doc = OssieSemanticModel.from_ossie_yaml(MODEL)
    bundle = OssieToSupersetConverter(sql_dialect="duckdb", joined_datasets=joined).convert(doc).output
    seen = {}
    for d in bundle.datasets.values():
        source = f"({d['sql']}) AS virtual_table" if d["sql"] else f"{d['schema']}.{d['table_name']}"
        for m in d["metrics"]:
            seen[m["metric_name"]] = float(con.execute(f"SELECT {m['expression']} FROM {source}").fetchone()[0])
    expected = {k: v for k, v in EXPECTED.items()
                if joined or k not in ("real_net", "emea_customers_with_orders")}
    assert seen == pytest.approx(expected)


def test_calculated_columns_evaluate(con):
    doc = OssieSemanticModel.from_ossie_yaml(MODEL)
    bundle = OssieToSupersetConverter(sql_dialect="duckdb").convert(doc).output
    orders = next(d for d in bundle.datasets.values() if d["table_name"] == "orders")
    exprs = {c["column_name"]: c["expression"] or c["column_name"] for c in orders["columns"]}
    rows = con.execute(f"SELECT {exprs['net_amount']} FROM main.orders ORDER BY order_id").fetchall()
    assert [float(r[0]) for r in rows] == [90.0, 50.0, 120.0, 100.0]
