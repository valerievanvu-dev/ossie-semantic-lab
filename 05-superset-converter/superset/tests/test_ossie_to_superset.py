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

"""Export: Ossie -> Superset."""

from __future__ import annotations

import pytest
from ossie import OssieSemanticModel

from conftest import example_models, load_model
from ossie_superset import ConverterIssueType as T
from ossie_superset import OssieToSupersetConverter
from superset_schema import problems

MODEL = """
version: "0.3.0.dev0"
name: shop
datasets:
  - name: orders
    source: analytics.sales.orders
    primary_key: [order_id]
    fields:
      - name: order_id
        expression: {sql: order_id}
        datatype: Integer
      - name: customer_id
        expression: {sql: cust_id}
        datatype: Integer
      - name: order_date
        expression: {sql: order_ts}
        datatype: DateTime
      - name: net_amount
        expression: {sql: amount - discount}
        datatype: Decimal
      - name: status
        expression: {sql: status}
    metrics:
      - name: total_net
        expression: {sql: SUM(net_amount)}
      - name: gross
        expression: {sql: SUM(source.amount)}
  - name: customers
    source: "SELECT id, region FROM crm.customers WHERE NOT is_test"
    fields:
      - name: id
        expression: {sql: id}
      - name: region
        expression: {sql: region}
        ai_context: {synonyms: [geo]}
relationships:
  - name: orders_to_customers
    from: orders
    to: customers
    from_columns: [customer_id]
    to_columns: [id]
metrics:
  - name: completed_net
    expression: {sql: "SUM(orders.net_amount) FILTER (WHERE orders.status = 'complete')"}
  - name: emea_net
    expression: {sql: "SUM(CASE WHEN customers.region = 'EMEA' THEN orders.net_amount END)"}
  - name: net_per_customer
    expression: {sql: SUM(orders.net_amount) / COUNT(DISTINCT customers.id)}
"""


@pytest.fixture
def doc() -> OssieSemanticModel:
    return OssieSemanticModel.from_ossie_yaml(MODEL)


def _ds(bundle, name):
    return next(d for d in bundle.datasets.values() if d["table_name"] == name)


def test_physical_and_virtual_datasets(doc):
    b = OssieToSupersetConverter().convert(doc).output
    orders, customers = _ds(b, "orders"), _ds(b, "customers")
    assert (orders.get("catalog"), orders["schema"], orders["sql"]) == ("analytics", "sales", None)
    assert customers["sql"].startswith("SELECT id, region") and customers["table_name"] == "customers"


def test_columns_physical_vs_calculated(doc):
    cols = {c["column_name"]: c for c in _ds(OssieToSupersetConverter().convert(doc).output, "orders")["columns"]}
    assert cols["order_id"]["expression"] is None            # plain column keeps its name
    assert cols["customer_id"]["expression"] == "cust_id"    # renamed column becomes calculated
    assert cols["net_amount"]["expression"] == "amount - discount"
    assert cols["order_date"]["is_dttm"] is True and cols["order_id"]["is_dttm"] is False
    assert cols["order_date"]["type"] == "TIMESTAMP WITHOUT TIME ZONE"


def test_main_dttm_col_is_first_time_field(doc):
    assert _ds(OssieToSupersetConverter().convert(doc).output, "orders")["main_dttm_col"] == "order_date"


def test_dataset_metrics_inline_fields_and_source_columns(doc):
    mets = {m["metric_name"]: m["expression"] for m in
            _ds(OssieToSupersetConverter().convert(doc).output, "orders")["metrics"]}
    assert mets["total_net"] == "SUM((amount - discount))"
    assert mets["gross"] == "SUM(amount)"


def test_single_dataset_model_metric_is_placed(doc):
    res = OssieToSupersetConverter().convert(doc)
    mets = {m["metric_name"]: m for m in _ds(res.output, "orders")["metrics"]}
    assert "completed_net" in mets
    assert "orders." not in mets["completed_net"]["expression"]
    assert mets["completed_net"]["extra"]["ossie"]["scope"] == "model"


def test_cross_dataset_metric_dropped_by_default(doc):
    res = OssieToSupersetConverter().convert(doc)
    dropped = [i for i in res.issues if i.issue_type == T.CROSS_DATASET_METRIC_DROPPED]
    assert [i.element_name for i in dropped] == ["emea_net", "net_per_customer"]
    assert any(i.issue_type == T.RELATIONSHIPS_NOT_REPRESENTABLE for i in res.issues)


def test_cross_dataset_metric_on_joined_dataset(doc):
    res = OssieToSupersetConverter(joined_datasets=True).convert(doc)
    joined = _ds(res.output, "orders_joined")
    assert "LEFT JOIN" in joined["sql"]
    names = {c["column_name"] for c in joined["columns"]}
    assert {"orders__net_amount", "customers__id", "customers__region"} <= names
    m = next(m for m in joined["metrics"] if m["metric_name"] == "emea_net")
    assert m["expression"] == "SUM(CASE WHEN customers__region = 'EMEA' THEN orders__net_amount END)"
    assert any(i.issue_type == T.CROSS_DATASET_METRIC_JOINED for i in res.issues)


def test_metric_aggregating_two_datasets_is_never_joined(doc):
    # SUM over orders / COUNT over customers: on a joined dataset the count would only
    # see customers that have orders, so the converter refuses rather than change the number.
    res = OssieToSupersetConverter(joined_datasets=True).convert(doc)
    assert "net_per_customer" in [i.element_name for i in res.issues
                                  if i.issue_type == T.CROSS_DATASET_METRIC_DROPPED]


def test_output_is_deterministic(doc):
    a = OssieToSupersetConverter().convert(doc).output
    b = OssieToSupersetConverter().convert(doc).output
    assert a.datasets == b.datasets and a.databases == b.databases


def test_roundtrip_block_can_be_disabled(doc):
    b = OssieToSupersetConverter(roundtrip_metadata=False).convert(doc).output
    for d in b.datasets.values():
        assert not (d.get("extra") or {}).get("ossie")
        for x in d["columns"] + d["metrics"]:
            assert not (x.get("extra") or {}).get("ossie")


def test_database_options(doc):
    b = OssieToSupersetConverter(database_name="dwh", database_uri="snowflake://u@acct/db",
                                 database_uuid="0c6b2a0e-1111-4222-8333-944455556666").convert(doc).output
    (db,) = b.databases.values()
    assert db["database_name"] == "dwh" and db["uuid"] == "0c6b2a0e-1111-4222-8333-944455556666"
    assert all(d["database_uuid"] == db["uuid"] for d in b.datasets.values())


def test_transpiles_to_target_dialect():
    doc = OssieSemanticModel.from_ossie_yaml("""
version: "0.3.0.dev0"
name: t
datasets:
  - name: e
    source: s.e
    fields:
      - name: day
        expression: {sql: "DATE_TRUNC('day', ts)"}
    metrics:
      - name: n
        expression: {sql: "COUNT(DISTINCT day)"}
""")
    b = OssieToSupersetConverter(sql_dialect="bigquery").convert(doc).output
    col = _ds(b, "e")["columns"][0]
    assert col["expression"] == "DATE_TRUNC(ts, DAY)"


def test_prefers_named_dialect():
    doc = OssieSemanticModel.from_ossie_yaml("""
version: "0.3.0.dev0"
name: t
datasets:
  - name: e
    source: s.e
    fields:
      - name: email
        expression:
          sql: LOWER(email)
          nonportable_dialects: [{dialect: SNOWFLAKE, expression: "LOWER(email)::VARCHAR"}]
""")
    b = OssieToSupersetConverter(dialect_name="SNOWFLAKE").convert(doc).output
    assert _ds(b, "e")["columns"][0]["expression"] == "LOWER(email)::VARCHAR"


@pytest.mark.parametrize("path", example_models(), ids=lambda p: p.name)
@pytest.mark.parametrize("joined", [False, True])
def test_examples_produce_importable_bundles(path, joined):
    b = OssieToSupersetConverter(joined_datasets=joined).convert(load_model(path)).output
    assert problems(b) == []
