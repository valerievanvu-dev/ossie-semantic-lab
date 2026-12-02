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

"""Import: Superset -> Ossie."""

from __future__ import annotations

import pytest

from ossie_superset import ConversionError, SupersetBundle, SupersetToOssieConverter, read_bundle
from ossie_superset import ConverterIssueType as T


@pytest.fixture
def result(superset_export):
    return SupersetToOssieConverter("warehouse_model").convert(read_bundle(superset_export))


def _ds(doc, name):
    return next(d for d in doc.datasets if d.name == name)


def _issues(result, kind):
    return sorted(i.element_name for i in result.issues if i.issue_type == kind)


def test_output_validates_against_ossie_schema(result, ossie_schema):
    data = result.output.model_dump(mode="json", exclude_none=True, by_alias=True)
    assert list(ossie_schema.iter_errors(data)) == []


def test_physical_dataset_source(result):
    assert _ds(result.output, "orders").source == "public.orders"


def test_virtual_dataset_source_is_sql(result):
    assert _ds(result.output, "customer_ltv").source.startswith("SELECT customer_id")


def test_columns_become_fields(result):
    fields = {f.name: f for f in _ds(result.output, "orders").fields}
    assert fields["order_id"].expression.sql == "order_id"
    assert fields["order_month"].expression.sql == "DATE_TRUNC('month', order_date)"
    assert fields["order_date"].datatype.value == "DateTime" and fields["order_date"].dimension is None
    # is_dttm on a DATE column is implied by the datatype; on a string it would be explicit
    assert fields["order_month"].datatype.value == "Date"
    assert fields["amount"].datatype.value == "Decimal" and fields["status"].datatype.value == "String"


def test_inactive_columns_and_unknown_types(result):
    names = {f.name for f in _ds(result.output, "orders").fields}
    assert "legacy_code" not in names
    assert _issues(result, T.INACTIVE_COLUMN_SKIPPED) == ["orders.legacy_code"]
    geo = next(f for f in _ds(result.output, "orders").fields if f.name == "geo_point")
    assert geo.datatype.value == "Opaque"
    assert _issues(result, T.TYPE_NOT_PORTABLE) == ["orders.geo_point"]


def test_metric_name_colliding_with_column_is_renamed(result):
    names = [m.name for m in _ds(result.output, "orders").metrics]
    assert "order_month_metric" in names and "order_month" not in names
    assert _issues(result, T.METRIC_NAME_COLLISION) == ["orders.order_month"]


def test_jinja_is_reported_not_silently_converted(result):
    assert "revenue_this_period" not in [m.name for m in _ds(result.output, "orders").metrics]
    assert _issues(result, T.TEMPLATED_SQL) == ["orders.revenue_this_period", "regional_targets"]


def test_charts_are_ignored(result):
    assert _issues(result, T.ASSET_IGNORED) == ["charts/Revenue_by_month_12.yaml"]


def test_superset_only_properties_kept_in_extension(result):
    orders = _ds(result.output, "orders")
    (ext,) = [e for e in orders.nonportable_extensions if e.vendor_name == "SUPERSET"]
    assert ext.data["uuid"] == "1f3a5c7e-2b4d-4e6f-8a9b-0c1d2e3f4a5b"
    assert ext.data["extra"]["certification"]["certified_by"] == "Data Platform"
    revenue = next(m for m in orders.metrics if m.name == "revenue")
    (mext,) = revenue.nonportable_extensions
    assert mext.data["d3format"] == "$,.2f" and mext.data["currency"]["symbol"] == "USD"


def test_no_credentials_are_carried(result):
    model_ext = next(e for e in result.output.nonportable_extensions if e.vendor_name == "SUPERSET")
    for db in model_ext.data["databases"]:
        assert "password" not in db and "encrypted_extra" not in db


def test_metric_references_to_undeclared_columns_use_source():
    bundle = SupersetBundle(datasets={"datasets/db/t.yaml": {
        "table_name": "t", "schema": "s", "sql": None, "uuid": "1f3a5c7e-2b4d-4e6f-8a9b-0c1d2e3f4a50",
        "database_uuid": "9a0b6f0e-4c1d-4f63-9a52-1d3a9f2b7c10", "version": "1.0.0",
        "columns": [{"column_name": "amount", "type": "INT"},
                    {"column_name": "is_big", "expression": "amount > 10", "type": "BOOLEAN"}],
        "metrics": [{"metric_name": "m", "expression": "SUM(amount) + SUM(discount)"}]}})
    doc = SupersetToOssieConverter().convert(bundle).output
    assert doc.datasets[0].metrics[0].expression.sql == "SUM(amount) + SUM(source.discount)"


def test_empty_bundle_is_an_error():
    with pytest.raises(ConversionError):
        SupersetToOssieConverter().convert(SupersetBundle())
