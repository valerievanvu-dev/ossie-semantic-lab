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

"""Map between Ossie data types and the type strings Superset stores on columns.

Superset records whatever type string the database driver reported (``VARCHAR``,
``BIGINT``, ``TIMESTAMP WITH TIME ZONE``, ``INT64``...). Import reduces it to the
Ossie vocabulary; export writes a widely understood SQL type name.
"""

from __future__ import annotations

import re

OSSIE_TO_SUPERSET: dict[str, str] = {
    "String": "VARCHAR",
    "Integer": "BIGINT",
    "Decimal": "DECIMAL",
    "Float": "DOUBLE PRECISION",
    "Boolean": "BOOLEAN",
    "Date": "DATE",
    "Time": "TIME",
    "DateTime": "TIMESTAMP WITHOUT TIME ZONE",
    "DateTimeTz": "TIMESTAMP WITH TIME ZONE",
}
TEMPORAL = {"Date", "Time", "DateTime", "DateTimeTz"}

_RULES: list[tuple[str, str]] = [
    (r"^(TIMESTAMP\s*WITH\s*(LOCAL\s+)?TIME\s*ZONE|TIMESTAMPTZ|TIMESTAMP_TZ|TIMESTAMP_LTZ|DATETIMEOFFSET)", "DateTimeTz"),
    (r"^(TIMESTAMP|DATETIME|TIMESTAMP_NTZ|SMALLDATETIME|DATETIME2)", "DateTime"),
    (r"^DATE$", "Date"),
    (r"^(TIME|TIME\s*WITHOUT\s*TIME\s*ZONE)$", "Time"),
    (r"^(BOOL|BOOLEAN|BIT)$", "Boolean"),
    (r"^(TINYINT|SMALLINT|MEDIUMINT|INT|INTEGER|BIGINT|HUGEINT|INT\d+|UINT\d+|LONG|SERIAL|BIGSERIAL|UBIGINT|UINTEGER|USMALLINT|UTINYINT)$", "Integer"),
    (r"^(DECIMAL|NUMERIC|NUMBER|DEC|MONEY|BIGNUMERIC)$", "Decimal"),
    (r"^(FLOAT\d*|DOUBLE(\s+PRECISION)?|REAL)$", "Float"),
    (r"^(CHAR|CHARACTER|VARCHAR|CHARACTER\s+VARYING|NCHAR|NVARCHAR|TEXT|STRING|NTEXT|CLOB|UUID|ENUM|LOWCARDINALITY)$", "String"),
]


def superset_type_to_ossie(type_str: str | None) -> tuple[str | None, bool]:
    """Return (ossie datatype or None, portable?). ``None`` input means unknown."""
    if not type_str or not type_str.strip():
        return None, True
    t = type_str.strip().upper()
    base = re.sub(r"\(.*\)", "", t).strip()
    # NUMBER(10, 0) and DECIMAL(18, 0) are integers in practice, but keep Decimal:
    # Ossie's Decimal is exact with unspecified scale, which covers both.
    for pattern, ossie in _RULES:
        if re.match(pattern, base):
            return ossie, True
    if base.startswith(("VARCHAR", "NVARCHAR", "CHAR")):
        return "String", True
    return "Opaque", False


def ossie_type_to_superset(datatype: str | None) -> str | None:
    if datatype is None or datatype == "Opaque":
        return None
    return OSSIE_TO_SUPERSET.get(datatype)
