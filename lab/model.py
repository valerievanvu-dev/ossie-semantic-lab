"""Load an Ossie semantic model and index it for lookups.

Parsing and type validation come from the official ``apache-ossie`` Python SDK
(Pydantic models). This module adds the indexes the other projects need: fields by
``dataset.field``, metrics by name, and the many-to-one join graph.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from ossie import OssieDataset, OssieField, OssieMetric, OssieSemanticModel

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MODEL = REPO_ROOT / "models" / "orbitly.ossie.yaml"
TIME_TYPES = {"Date", "Time", "DateTime", "DateTimeTz"}


class ModelError(ValueError):
    """The model or a query against it is invalid."""


def _ai(obj) -> dict:
    ctx = getattr(obj, "ai_context", None)
    if ctx is None:
        return {}
    if isinstance(ctx, str):
        return {"instructions": ctx}
    return ctx.model_dump(exclude_none=True)


def is_time_field(f: OssieField) -> bool:
    if f.dimension is not None and f.dimension.is_time is not None:
        return f.dimension.is_time
    return f.datatype is not None and f.datatype.value in TIME_TYPES


@dataclass
class MetricInfo:
    name: str                  # how a query names it: "net_revenue" or "invoices.invoice_count"
    metric: OssieMetric
    dataset: str | None        # set for dataset-scoped metrics

    @property
    def sql(self) -> str:
        if not self.metric.expression.sql:
            raise ModelError(f"metric {self.name} has no portable sql expression")
        return self.metric.expression.sql

    def describe(self) -> dict:
        d = {
            "name": self.name,
            "scope": f"dataset:{self.dataset}" if self.dataset else "model",
            "description": " ".join((self.metric.description or "").split()),
            "datatype": self.metric.datatype.value if self.metric.datatype else None,
            "expression": " ".join(self.sql.split()),
        }
        ai = _ai(self.metric)
        if ai:
            d["ai_context"] = ai
        return d


@dataclass
class Edge:
    to: str
    from_cols: list[str]
    to_cols: list[str]
    relationship: str


@dataclass
class SemanticModel:
    doc: OssieSemanticModel
    path: Path | None = None
    datasets: dict[str, OssieDataset] = field(default_factory=dict)
    fields: dict[str, OssieField] = field(default_factory=dict)       # "dataset.field" -> field
    metrics: dict[str, MetricInfo] = field(default_factory=dict)
    graph: dict[str, list[Edge]] = field(default_factory=dict)        # many-to-one edges

    @classmethod
    def load(cls, path: Path | str = DEFAULT_MODEL) -> "SemanticModel":
        path = Path(path)
        text = path.read_text(encoding="utf-8")
        doc = (OssieSemanticModel.from_ossie_json(text) if path.suffix == ".json"
               else OssieSemanticModel.from_ossie_yaml(text))
        return cls.from_document(doc, path)

    @classmethod
    def from_document(cls, doc: OssieSemanticModel, path: Path | None = None) -> "SemanticModel":
        m = cls(doc=doc, path=path)
        for ds in doc.datasets:
            m.datasets[ds.name] = ds
            m.graph[ds.name] = []
            for f in ds.fields or []:
                m.fields[f"{ds.name}.{f.name}"] = f
            for met in ds.metrics or []:
                m.metrics[f"{ds.name}.{met.name}"] = MetricInfo(f"{ds.name}.{met.name}", met, ds.name)
        for met in doc.metrics or []:
            m.metrics[met.name] = MetricInfo(met.name, met, None)
        for rel in doc.relationships or []:
            card = rel.cardinality.value if rel.cardinality else "ManyToOne"
            fwd = Edge(rel.to, rel.from_columns, rel.to_columns, rel.name)
            back = Edge(rel.from_dataset, rel.to_columns, rel.from_columns, rel.name)
            if card in ("ManyToOne", "OneToOne"):
                m.graph[rel.from_dataset].append(fwd)
            if card in ("OneToMany", "OneToOne"):
                m.graph[rel.to].append(back)
        return m

    # -- lookups -------------------------------------------------------------------
    def field(self, ref: str) -> OssieField:
        try:
            return self.fields[ref]
        except KeyError:
            raise ModelError(f"unknown field {ref!r}; expected dataset.field, e.g. accounts.region") from None

    def metric(self, name: str) -> MetricInfo:
        try:
            return self.metrics[name]
        except KeyError:
            raise ModelError(f"unknown metric {name!r}; known metrics: {', '.join(self.metrics)}") from None

    def join_path(self, start: str, target: str) -> list[tuple[str, Edge]]:
        """Shortest many-to-one path from ``start`` to ``target`` as (from_dataset, edge) hops.

        Following only many-to-one edges guarantees a join never duplicates rows of
        ``start``, so aggregates over ``start`` stay correct (no fan-out).
        """
        if start == target:
            return []
        prev: dict[str, tuple[str, Edge]] = {}
        seen = {start}
        queue = deque([start])
        while queue:
            node = queue.popleft()
            for edge in self.graph.get(node, []):
                if edge.to in seen:
                    continue
                seen.add(edge.to)
                prev[edge.to] = (node, edge)
                if edge.to == target:
                    path = []
                    cur = target
                    while cur != start:
                        p, e = prev[cur]
                        path.append((p, e))
                        cur = p
                    return list(reversed(path))
                queue.append(edge.to)
        raise ModelError(f"no many-to-one join path from {start} to {target}")

    def reaches(self, start: str, target: str) -> bool:
        try:
            self.join_path(start, target)
            return True
        except ModelError:
            return False

    # -- catalog views used by the agent and MCP server ------------------------------
    def dimensions(self) -> list[dict]:
        out = []
        for ref, f in self.fields.items():
            d = {"name": ref, "datatype": f.datatype.value if f.datatype else None,
                 "is_time": is_time_field(f)}
            if f.description:
                d["description"] = " ".join(f.description.split())
            ai = _ai(f)
            if ai:
                d["ai_context"] = ai
            out.append(d)
        return out

    def model_instructions(self) -> dict:
        return {"name": self.doc.name, "description": " ".join((self.doc.description or "").split()),
                "ai_context": _ai(self.doc)}
