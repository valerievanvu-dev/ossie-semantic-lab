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

"""CLI, bundle I/O, type mapping and expression helpers."""

from __future__ import annotations

import zipfile

import pytest
import yaml

from conftest import FIXTURES
from ossie_superset import expressions as ex
from ossie_superset.cli import main
from ossie_superset.types_map import ossie_type_to_superset, superset_type_to_ossie


@pytest.mark.parametrize("raw,expected", [
    ("VARCHAR(255)", ("String", True)), ("TEXT", ("String", True)), ("BIGINT", ("Integer", True)),
    ("INT64", ("Integer", True)), ("NUMERIC(12, 2)", ("Decimal", True)), ("NUMBER(38,0)", ("Decimal", True)),
    ("DOUBLE PRECISION", ("Float", True)), ("FLOAT64", ("Float", True)), ("BOOLEAN", ("Boolean", True)),
    ("DATE", ("Date", True)), ("TIMESTAMP WITHOUT TIME ZONE", ("DateTime", True)),
    ("TIMESTAMP WITH TIME ZONE", ("DateTimeTz", True)), ("TIMESTAMP_LTZ", ("DateTimeTz", True)),
    ("TIMESTAMPTZ", ("DateTimeTz", True)), ("DATETIME", ("DateTime", True)), ("TIME", ("Time", True)),
    ("GEOGRAPHY", ("Opaque", False)), (None, (None, True)), ("", (None, True)),
])
def test_superset_type_to_ossie(raw, expected):
    assert superset_type_to_ossie(raw) == expected


def test_every_ossie_type_maps_back():
    for t in ["String", "Integer", "Decimal", "Float", "Boolean", "Date", "Time", "DateTime", "DateTimeTz"]:
        assert superset_type_to_ossie(ossie_type_to_superset(t))[0] == t


@pytest.mark.parametrize("source,simple", [
    ("db.schema.table", True), ("schema.table", True), ("table", True), ('"my db"."s"."t"', True),
    ("SELECT * FROM t", False), ("(SELECT 1)", False),
])
def test_is_simple_source(source, simple):
    assert ex.is_simple_source(source) is simple


def test_helpers():
    assert ex.bare_column("amount") == "amount" and ex.bare_column("a + b") is None
    assert ex.has_jinja("x = {{ y }}") and not ex.has_jinja("x = 1")
    assert ex.dialect_from_uri("postgresql+psycopg2://u@h/db") == "postgres"
    assert ex.dialect_from_uri("bigquery://project") == "bigquery"
    assert ex.aggregate_tables("SUM(a.x) - SUM(b.y)") == [{"a"}, {"b"}]


def test_cli_export_zip_and_import(tmp_path, capsys):
    model = FIXTURES / "ossie" / "tpcds_semantic_model.yaml"
    out = tmp_path / "bundle.zip"
    assert main(["export", "-i", str(model), "-o", str(out)]) == 0
    with zipfile.ZipFile(out) as zf:
        names = zf.namelist()
    assert "ossie_export/metadata.yaml" in names
    assert any(n.startswith("ossie_export/datasets/") for n in names)
    back = tmp_path / "back.yaml"
    assert main(["import", str(out), str(back)]) == 0
    assert yaml.safe_load(back.read_text())["name"] == yaml.safe_load(model.read_text())["name"]


def test_cli_reports_issues_on_stderr(tmp_path, capsys, superset_export):
    assert main(["import", "-i", str(superset_export), "-o", str(tmp_path / "m.json")]) == 0
    err = capsys.readouterr().err
    assert "TEMPLATED_SQL (2)" in err and "ASSET_IGNORED (1)" in err


def test_cli_missing_input_is_an_error(tmp_path, capsys):
    assert main(["import", "-i", str(tmp_path / "nope"), "-o", str(tmp_path / "m.yaml")]) == 1
