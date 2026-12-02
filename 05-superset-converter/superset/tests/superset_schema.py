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

"""The keys Superset's bundle importer accepts, for conformance checks in tests.

Superset validates bundles with marshmallow schemas that reject unknown keys, so a
converter that writes one extra key produces a bundle Superset will not import.
Field lists are taken from apache/superset master at d5cacf6c:
  superset/datasets/schemas.py      ImportV1DatasetSchema, ImportV1ColumnSchema, ImportV1MetricSchema
  superset/databases/schemas.py     ImportV1DatabaseSchema (allow_file_upload is renamed on load)
  superset/commands/importers/v1/utils.py  MetadataSchema
"""

from __future__ import annotations

import uuid

DATASET_KEYS = {
    "always_filter_main_dttm", "cache_timeout", "catalog", "columns", "currency_code_column", "data", "data_file",
    "database_uuid", "default_endpoint", "description", "external_url", "extra", "fetch_values_predicate",
    "filter_select_enabled", "folders", "is_managed_externally", "main_dttm_col", "metrics", "normalize_columns",
    "offset", "params", "partition_column", "partition_mapped_column", "schema", "source_db_engine", "sql",
    "table_name", "template_params", "uuid", "version",
}
DATASET_REQUIRED = {"table_name", "uuid", "version", "database_uuid"}
COLUMN_KEYS = {
    "advanced_data_type", "column_name", "datetime_format", "description", "expression", "extra", "filterable",
    "groupby", "is_active", "is_dttm", "partition_transform_is_monotonic", "partition_value_transform",
    "python_date_format", "type", "uuid", "verbose_name",
}
METRIC_KEYS = {"currency", "d3format", "description", "expression", "extra", "metric_name", "metric_type", "uuid",
               "verbose_name", "warning_text"}
DATABASE_KEYS = {
    "allow_csv_upload", "allow_file_upload", "allow_ctas", "allow_cvas", "allow_dml", "allow_run_async",
    "cache_timeout", "configuration_method", "database_name", "encrypted_extra", "expose_in_sqllab",
    "external_url", "extra", "impersonate_user", "is_managed_externally", "masked_encrypted_extra", "password",
    "sqlalchemy_uri", "ssh_tunnel", "uuid", "version",
}
BOOL_KEYS = {"is_dttm", "is_active", "groupby", "filterable", "filter_select_enabled", "normalize_columns",
             "always_filter_main_dttm"}


def _uuid_ok(v) -> bool:
    try:
        uuid.UUID(str(v))
        return True
    except ValueError:
        return False


def problems(bundle) -> list[str]:
    out = []
    if bundle.metadata.get("version") != "1.0.0":
        out.append("metadata.yaml version must be 1.0.0")
    for path, db in bundle.databases.items():
        extra = set(db) - DATABASE_KEYS
        if extra:
            out.append(f"{path}: unknown keys {sorted(extra)}")
        for k in ("database_name", "sqlalchemy_uri", "uuid", "version"):
            if k not in db:
                out.append(f"{path}: missing {k}")
    db_uuids = {str(d["uuid"]) for d in bundle.databases.values()}
    for path, d in bundle.datasets.items():
        extra = set(d) - DATASET_KEYS
        if extra:
            out.append(f"{path}: unknown keys {sorted(extra)}")
        missing = DATASET_REQUIRED - set(d)
        if missing:
            out.append(f"{path}: missing {sorted(missing)}")
        if not _uuid_ok(d.get("uuid")) or not _uuid_ok(d.get("database_uuid")):
            out.append(f"{path}: uuid and database_uuid must be UUIDs")
        if str(d.get("database_uuid")) not in db_uuids:
            out.append(f"{path}: database_uuid has no database file in the bundle")
        if d.get("extra") is not None and not isinstance(d["extra"], dict):
            out.append(f"{path}: extra must be a mapping")
        for c in d.get("columns") or []:
            if set(c) - COLUMN_KEYS:
                out.append(f"{path}: column {c.get('column_name')} unknown keys {sorted(set(c) - COLUMN_KEYS)}")
            if not isinstance(c.get("column_name"), str):
                out.append(f"{path}: column without column_name")
            for k in BOOL_KEYS & set(c):
                if c[k] is not None and not isinstance(c[k], bool):
                    out.append(f"{path}: column {c['column_name']}.{k} must be boolean")
        names = [m.get("metric_name") for m in d.get("metrics") or []]
        if len(names) != len(set(names)):
            out.append(f"{path}: duplicate metric names")
        for m in d.get("metrics") or []:
            if set(m) - METRIC_KEYS:
                out.append(f"{path}: metric {m.get('metric_name')} unknown keys {sorted(set(m) - METRIC_KEYS)}")
            if not isinstance(m.get("expression"), str) or not m["expression"]:
                out.append(f"{path}: metric {m.get('metric_name')} needs an expression")
    return out
