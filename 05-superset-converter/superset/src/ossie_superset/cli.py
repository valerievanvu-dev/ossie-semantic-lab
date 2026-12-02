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

"""Command line interface for the Ossie <> Apache Superset converter.

    ossie-superset export -i model.yaml -o bundle_dir [--zip] [--database-uri URI] [--joined-datasets]
    ossie-superset import -i bundle.zip -o model.yaml [--name my_model]
"""

from __future__ import annotations

import argparse
import sys
from collections import defaultdict
from pathlib import Path

from ossie import OssieSemanticModel

from ossie_superset.bundle import read_bundle, write_bundle
from ossie_superset.converter_issues import ConversionError, ConverterIssue
from ossie_superset.ossie_to_superset import OssieToSupersetConverter
from ossie_superset.superset_to_ossie import SupersetToOssieConverter


def _print_issues(issues: list[ConverterIssue]) -> None:
    grouped: dict[str, list[ConverterIssue]] = defaultdict(list)
    for i in issues:
        grouped[i.issue_type.value].append(i)
    for kind, items in sorted(grouped.items()):
        print(f"{kind} ({len(items)})", file=sys.stderr)
        for i in items:
            print(f"  {i.element_name}" + (f": {i.detail}" if i.detail else ""), file=sys.stderr)


def _load_model(path: Path) -> OssieSemanticModel:
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".json":
        return OssieSemanticModel.from_ossie_json(text)
    return OssieSemanticModel.from_ossie_yaml(text)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ossie-superset", description="Convert between Apache Ossie and Apache Superset.")
    sub = p.add_subparsers(dest="command", required=True)

    e = sub.add_parser("export", help="Ossie model -> Superset dataset bundle")
    e.add_argument("input_pos", nargs="?", metavar="INPUT")
    e.add_argument("output_pos", nargs="?", metavar="OUTPUT")
    e.add_argument("-i", "--input", type=Path)
    e.add_argument("-o", "--output", type=Path)
    e.add_argument("--zip", action="store_true", help="write a ZIP that Superset's Import dialog accepts")
    e.add_argument("--database-name", help="Superset database name (default: ossie)")
    e.add_argument("--database-uri", help="SQLAlchemy URI for the database file in the bundle")
    e.add_argument("--database-uuid", help="attach the datasets to this existing Superset database")
    e.add_argument("--sql-dialect", help="sqlglot dialect for expressions (default: from --database-uri)")
    e.add_argument("--dialect", dest="dialect_name", help="prefer this nonportable_dialects entry, e.g. POSTGRES")
    e.add_argument("--joined-datasets", action="store_true",
                   help="put cross-dataset metrics on generated joined virtual datasets")
    e.add_argument("--no-roundtrip-metadata", action="store_true",
                   help="do not embed the extra.ossie block (import then cannot restore Ossie-only properties)")

    i = sub.add_parser("import", help="Superset bundle (directory, ZIP or dataset YAML) -> Ossie model")
    i.add_argument("input_pos", nargs="?", metavar="INPUT")
    i.add_argument("output_pos", nargs="?", metavar="OUTPUT")
    i.add_argument("-i", "--input", type=Path)
    i.add_argument("-o", "--output", type=Path)
    i.add_argument("--name", default="superset_model", help="model name when the bundle does not carry one")
    i.add_argument("--sql-dialect", help="sqlglot dialect of the Superset SQL (default: from the database URI)")

    args = p.parse_args(argv)
    src = args.input or (Path(args.input_pos) if args.input_pos else None)
    dst = args.output or (Path(args.output_pos) if args.output_pos else None)
    if src is None or dst is None:
        p.error("give an input and an output (-i/-o or positional)")

    try:
        if args.command == "export":
            conv = OssieToSupersetConverter(
                database_name=args.database_name, database_uri=args.database_uri,
                database_uuid=args.database_uuid, sql_dialect=args.sql_dialect, dialect_name=args.dialect_name,
                joined_datasets=args.joined_datasets, roundtrip_metadata=not args.no_roundtrip_metadata)
            result = conv.convert(_load_model(src))
            path = write_bundle(result.output, dst, as_zip=args.zip or dst.suffix == ".zip")
            print(f"Wrote {len(result.output.datasets)} dataset(s) to {path}")
        else:
            result = SupersetToOssieConverter(args.name, args.sql_dialect).convert(read_bundle(src))
            dst.parent.mkdir(parents=True, exist_ok=True)
            text = result.output.to_ossie_json() if dst.suffix.lower() == ".json" else result.output.to_ossie_yaml()
            dst.write_text(text, encoding="utf-8")
            print(f"Wrote {len(result.output.datasets)} dataset(s) to {dst}")
    except (ConversionError, FileNotFoundError, ValueError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    _print_issues(result.issues)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
