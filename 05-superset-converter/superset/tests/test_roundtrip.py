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

"""Round trips in both directions."""

from __future__ import annotations

import copy
import json

import pytest

from conftest import dump, example_models, load_model
from ossie_superset import (ConverterIssueType as T, OssieToSupersetConverter, SupersetToOssieConverter,
                            read_bundle, write_bundle)


@pytest.mark.parametrize("path", example_models(), ids=lambda p: p.name)
@pytest.mark.parametrize("joined", [False, True], ids=["plain", "joined"])
@pytest.mark.parametrize("as_zip", [False, True], ids=["dir", "zip"])
def test_ossie_superset_ossie_is_identical(path, joined, as_zip, tmp_path, ossie_schema):
    doc = load_model(path)
    bundle = OssieToSupersetConverter(joined_datasets=joined).convert(doc).output
    written = write_bundle(bundle, tmp_path / "bundle", as_zip=as_zip)
    back = SupersetToOssieConverter().convert(read_bundle(written)).output
    assert dump(back) == dump(doc)
    assert list(ossie_schema.iter_errors(dump(back))) == []


def _strip_rt(d: dict) -> dict:
    d = json.loads(json.dumps(d))
    for x in [d] + d.get("columns", []) + d.get("metrics", []):
        if isinstance(x.get("extra"), dict):
            x["extra"].pop("ossie", None)
            if not x["extra"] and x is not d:
                x["extra"] = None
    if isinstance(d.get("extra"), dict) and not d["extra"]:
        d["extra"] = None
    return d


@pytest.mark.parametrize("roundtrip_metadata", [False, True])
def test_superset_ossie_superset_restores_the_bundle(superset_export, tmp_path, roundtrip_metadata):
    original = read_bundle(superset_export)
    doc = SupersetToOssieConverter("warehouse_model").convert(original).output
    again = OssieToSupersetConverter(roundtrip_metadata=roundtrip_metadata).convert(doc).output
    a = {d["table_name"]: d for d in original.datasets.values()}
    b = {d["table_name"]: _strip_rt(d) for d in again.datasets.values()}
    assert a == b
    assert list(original.databases.values()) == list(again.databases.values())
    assert original.metadata == again.metadata


def test_edit_in_superset_wins_and_keeps_ossie_only_properties(tmp_path):
    doc = load_model(next(p for p in example_models() if p.name == "tpcds_semantic_model.yaml"))
    bundle = OssieToSupersetConverter().convert(doc).output
    edited = copy.deepcopy(bundle)
    ds = next(d for d in edited.datasets.values() if d["columns"])
    col = ds["columns"][0]
    original_field = col["extra"]["ossie"]["field"]
    col["description"] = "Edited in Superset"
    back = SupersetToOssieConverter().convert(edited)
    field = next(f for d in back.output.datasets for f in d.fields or [] if f.name == original_field["name"]
                 and d.name == ds["extra"]["ossie"]["dataset"]["name"])
    assert field.description == "Edited in Superset"
    if "ai_context" in original_field:
        assert field.ai_context is not None
    assert any(i.issue_type == T.EDITED_IN_SUPERSET for i in back.issues)
