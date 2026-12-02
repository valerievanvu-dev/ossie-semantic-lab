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

"""Issues a conversion reports: anything lost, approximated or skipped."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Generic, TypeVar

T = TypeVar("T")


class ConverterIssueType(Enum):
    """The kind of information loss. Each comment names the direction and construct."""

    # Export: the metric references more than one dataset and its aggregates do not
    # share one anchor dataset, so no Superset dataset can compute it without
    # double counting. It is kept in the round-trip block and restored on import.
    CROSS_DATASET_METRIC_DROPPED = "CROSS_DATASET_METRIC_DROPPED"
    # Export: a cross-dataset metric was placed on a generated joined virtual dataset
    # (only with --joined-datasets).
    CROSS_DATASET_METRIC_JOINED = "CROSS_DATASET_METRIC_JOINED"
    # Export: Superset has no relationship model. Relationships are kept in the
    # round-trip block, and used to build joined datasets when requested.
    RELATIONSHIPS_NOT_REPRESENTABLE = "RELATIONSHIPS_NOT_REPRESENTABLE"
    # Export: the expression has no portable `sql` and no entry for the requested
    # dialect, so the first dialect offered is used.
    DIALECT_UNAVAILABLE = "DIALECT_UNAVAILABLE"
    # Export: the metric uses AGG(source.measure); Superset has no measure relations.
    MEASURE_REFERENCE_UNSUPPORTED = "MEASURE_REFERENCE_UNSUPPORTED"
    # Export/import: two metrics map to one name on a Superset dataset, or a
    # Superset metric shares its name with a column. The later one is renamed.
    METRIC_NAME_COLLISION = "METRIC_NAME_COLLISION"
    # Import: two Superset datasets have the same table_name; the later one is
    # qualified with its schema.
    DATASET_NAME_COLLISION = "DATASET_NAME_COLLISION"
    # Import: the SQL contains Jinja templating, which has no Ossie form. A virtual
    # dataset keeps its SQL as the source; a column or metric is skipped. The
    # original text is kept in the SUPERSET extension.
    TEMPLATED_SQL = "TEMPLATED_SQL"
    # Import: an inactive column (is_active: false) is skipped.
    INACTIVE_COLUMN_SKIPPED = "INACTIVE_COLUMN_SKIPPED"
    # Import: the column type has no portable Ossie data type; `Opaque` is used
    # and the Superset type is kept in the extension.
    TYPE_NOT_PORTABLE = "TYPE_NOT_PORTABLE"
    # Import: the element was edited in Superset after export from Ossie, so the
    # Superset version wins; Ossie-only properties (ai_context, labels) are kept.
    EDITED_IN_SUPERSET = "EDITED_IN_SUPERSET"
    # Import: the bundle has charts, dashboards or saved queries, which are not
    # semantic definitions and are ignored.
    ASSET_IGNORED = "ASSET_IGNORED"
    # Import: the metric expression does not parse, so its column references could
    # not be checked. It is kept verbatim.
    EXPRESSION_UNPARSED = "EXPRESSION_UNPARSED"


@dataclass(frozen=True)
class ConverterIssue:
    issue_type: ConverterIssueType
    element_name: str
    detail: str = ""

    def __str__(self) -> str:
        return f"{self.issue_type.value}: {self.element_name}" + (f" ({self.detail})" if self.detail else "")


@dataclass
class ConversionResult(Generic[T]):
    output: T
    issues: list[ConverterIssue] = field(default_factory=list)


class ConversionError(ValueError):
    """The input cannot be converted at all."""
