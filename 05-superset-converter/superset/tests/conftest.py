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

"""Shared fixtures.

Inside apache/ossie-converters the ``ossie`` submodule provides the schema and the
example models. Standalone, the copies under ``tests/fixtures/ossie`` (from
apache/ossie at commit 1969a97) and a vendored schema are used instead.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from ossie import OssieSemanticModel

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"
SUPERSET_EXPORT = FIXTURES / "superset_export"

_SCHEMA_CANDIDATES = [
    HERE.parents[1] / "ossie" / "core-spec" / "ossie-schema.json",          # apache/ossie-converters
    HERE.parents[2] / "vendor" / "ossie" / "ossie-schema.json",             # ossie-semantic-lab
]
_EXAMPLE_DIRS = [HERE.parents[1] / "ossie" / "examples", FIXTURES / "ossie"]


def load_model(path: Path) -> OssieSemanticModel:
    text = path.read_text(encoding="utf-8")
    return OssieSemanticModel.from_ossie_json(text) if path.suffix == ".json" else OssieSemanticModel.from_ossie_yaml(text)


def example_models() -> list[Path]:
    out: list[Path] = []
    for d in _EXAMPLE_DIRS:
        if d.is_dir():
            for p in sorted(d.glob("*.yaml")) + sorted(d.glob("*.json")):
                try:
                    load_model(p)
                except Exception:  # ontology and mapping documents are not semantic models
                    continue
                out.append(p)
            break
    return out


def dump(doc: OssieSemanticModel) -> dict:
    return doc.model_dump(mode="json", exclude_none=True, by_alias=True)


@pytest.fixture(scope="session")
def ossie_schema() -> dict:
    jsonschema = pytest.importorskip("jsonschema")
    for p in _SCHEMA_CANDIDATES:
        if p.exists():
            schema = json.loads(p.read_text(encoding="utf-8"))
            return jsonschema.Draft202012Validator(schema)
    pytest.skip("Ossie JSON schema not found")


@pytest.fixture
def superset_export() -> Path:
    return SUPERSET_EXPORT
