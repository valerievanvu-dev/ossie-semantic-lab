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

"""Read and write Superset import/export bundles (format version 1.0.0).

A bundle is a directory or ZIP file with one root folder that holds:

    metadata.yaml                    version: 1.0.0, type: SqlaTable, timestamp
    databases/<database>.yaml        one per database connection
    datasets/<database>/<table>.yaml one per dataset (physical table or SQL query)

Superset's own export (Datasets > Export, or ``superset export-datasources``) writes
this layout, and Datasets > Import reads it. Charts, dashboards and saved queries
may also appear; they are not semantic definitions, so this converter ignores them.
"""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

import yaml

EXPORT_VERSION = "1.0.0"
ASSET_DIRS = ("charts", "dashboards", "queries", "saved_queries")


@dataclass
class SupersetBundle:
    databases: dict[str, dict] = field(default_factory=dict)   # path in bundle -> payload
    datasets: dict[str, dict] = field(default_factory=dict)
    metadata: dict = field(default_factory=dict)
    ignored: list[str] = field(default_factory=list)

    def database_by_uuid(self) -> dict[str, dict]:
        return {str(d.get("uuid")): d for d in self.databases.values()}


def safe_name(name: str) -> str:
    """A file-system-safe name, close to what Superset's export produces."""
    s = re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("._-")
    return s or "unnamed"


def _dump(payload: dict) -> str:
    return yaml.safe_dump(payload, sort_keys=False, allow_unicode=True, default_flow_style=False, width=1000)


def write_bundle(bundle: SupersetBundle, out: Path, *, as_zip: bool = False, root: str = "ossie_export") -> Path:
    meta = bundle.metadata or {"version": EXPORT_VERSION, "type": "SqlaTable",
                               "timestamp": datetime.now(tz=timezone.utc).isoformat()}
    files = {"metadata.yaml": _dump(meta)}
    files |= {p: _dump(d) for p, d in bundle.databases.items()}
    files |= {p: _dump(d) for p, d in bundle.datasets.items()}
    if as_zip:
        out = out if out.suffix == ".zip" else out.with_suffix(".zip")
        out.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
            for rel, text in files.items():
                zf.writestr(f"{root}/{rel}", text)
        return out
    for rel, text in files.items():
        p = out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return out


def _classify(bundle: SupersetBundle, rel: str, text: str) -> None:
    parts = PurePosixPath(rel).parts
    if not rel.endswith((".yaml", ".yml")):
        return
    name = PurePosixPath(rel).name
    if name in ("metadata.yaml", "metadata.yml") and len(parts) == 1:
        bundle.metadata = yaml.safe_load(text) or {}
        return
    if parts and parts[0] in ASSET_DIRS:
        bundle.ignored.append(rel)
        return
    payload = yaml.safe_load(text)
    if not isinstance(payload, dict):
        return
    if parts and parts[0] == "databases" or "sqlalchemy_uri" in payload:
        bundle.databases[rel] = payload
    elif parts and parts[0] == "datasets" or "table_name" in payload:
        bundle.datasets[rel] = payload
    else:
        bundle.ignored.append(rel)


def _strip_root(names: list[str]) -> dict[str, str]:
    """Map archive names to bundle-relative paths, removing a single shared root folder."""
    roots = {PurePosixPath(n).parts[0] for n in names if len(PurePosixPath(n).parts) > 1}
    has_top_files = any(len(PurePosixPath(n).parts) == 1 for n in names)
    if len(roots) == 1 and not has_top_files and not roots & {"datasets", "databases"}:
        return {n: str(PurePosixPath(*PurePosixPath(n).parts[1:])) for n in names}
    return {n: n for n in names}


def read_bundle(path: Path) -> SupersetBundle:
    """Read a bundle from a directory, a ZIP file, or a single dataset YAML file."""
    bundle = SupersetBundle()
    path = Path(path)
    if path.is_dir():
        names = [str(p.relative_to(path).as_posix()) for p in sorted(path.rglob("*")) if p.is_file()]
        for orig, rel in _strip_root(names).items():
            _classify(bundle, rel, (path / orig).read_text(encoding="utf-8-sig"))
    elif zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as zf:
            names = sorted(n for n in zf.namelist() if not n.endswith("/"))
            for orig, rel in _strip_root(names).items():
                _classify(bundle, rel, io.TextIOWrapper(zf.open(orig), encoding="utf-8-sig").read())
    else:
        _classify(bundle, f"datasets/{path.name}", path.read_text(encoding="utf-8-sig"))
    return bundle
