"""A small tool-using Claude agent that answers one business question with one number.

Three conditions differ only in what the agent is given:

schema_only   the raw database schema and a few sample rows, plus a run_sql tool
with_ossie    the same, plus the full Ossie semantic model (YAML) in the prompt
ossie_tools   no SQL at all: semantic-layer tools (list/describe/query metrics)
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

import sqlglot
from sqlglot import exp

from lab.engine import Engine, jsonable
from lab.tools import TOOL_SPECS, SemanticTools

CONDITIONS = ("schema_only", "with_ossie", "ossie_tools")
AS_OF = "2026-11-30"
MAX_TURNS = 12
MAX_ROWS = 50

SUBMIT_TOOL = {
    "name": "submit_answer",
    "description": "Submit the final answer. Call exactly once, when you are confident.",
    "input_schema": {
        "type": "object",
        "properties": {
            "value": {"type": "number", "description": "The answer as a plain number: USD without symbols, "
                                                       "counts as integers, ratios as fractions (0.25, not 25%)."},
            "explanation": {"type": "string", "description": "One or two sentences on how you computed it."},
        },
        "required": ["value", "explanation"],
    },
}
RUN_SQL_TOOL = {
    "name": "run_sql",
    "description": f"Run one read-only DuckDB SELECT query. Returns at most {MAX_ROWS} rows.",
    "input_schema": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
}

BASE_PROMPT = f"""You are a data analyst at Orbitly, a B2B SaaS company.
Answer the user's question with a single number, using the tools available. Today's date is {AS_OF}.
Work it out with the tools; do not guess. When done, call submit_answer exactly once."""


def schema_context(engine: Engine) -> str:
    parts = ["Database (DuckDB). Tables:"]
    for (table_sql,) in engine.con.execute(
            "SELECT sql FROM duckdb_tables() WHERE schema_name = 'raw' ORDER BY table_name").fetchall():
        parts.append(table_sql.strip().rstrip(";") + ";")
    parts.append("\nSample rows:")
    for (name,) in engine.con.execute(
            "SELECT table_name FROM duckdb_tables() WHERE schema_name = 'raw' ORDER BY table_name").fetchall():
        cur = engine.con.execute(f"SELECT * FROM raw.{name} USING SAMPLE 3 ROWS (reservoir, 7)")
        cols = [d[0] for d in cur.description]
        parts.append(f"raw.{name}: " + json.dumps([dict(zip(cols, map(jsonable, r))) for r in cur.fetchall()]))
    return "\n".join(parts)


def build_setup(condition: str, engine: Engine, tools: SemanticTools) -> tuple[str, list[dict]]:
    if condition == "schema_only":
        return f"{BASE_PROMPT}\n\n{schema_context(engine)}", [RUN_SQL_TOOL, SUBMIT_TOOL]
    if condition == "with_ossie":
        yaml_text = engine.model.path.read_text(encoding="utf-8")
        return (f"{BASE_PROMPT}\n\n{schema_context(engine)}\n\n"
                "The data team maintains the semantic model below (Apache Ossie format). It is the source of "
                "truth for business definitions: follow its metric definitions and instructions when you write SQL. "
                "Dataset `source` values are the physical tables.\n\n```yaml\n" + yaml_text + "\n```",
                [RUN_SQL_TOOL, SUBMIT_TOOL])
    if condition == "ossie_tools":
        ov = json.dumps(tools.model_overview(), indent=2)
        return (f"{BASE_PROMPT}\n\nYou query data through Orbitly's governed semantic layer, not raw SQL. "
                f"Start with list_metrics. Model overview:\n{ov}", [*TOOL_SPECS, SUBMIT_TOOL])
    raise ValueError(f"unknown condition {condition}")


def run_sql(engine: Engine, query: str) -> dict:
    try:
        tree = sqlglot.parse_one(query, read="duckdb")
    except sqlglot.errors.ParseError as e:
        return {"error": f"parse error: {e}"}
    if not isinstance(tree, (exp.Select, exp.Union, exp.With, exp.Subquery)) and not tree.find(exp.Select):
        return {"error": "only SELECT queries are allowed"}
    try:
        cur = engine.con.execute(query)
        rows = cur.fetchmany(MAX_ROWS + 1)
    except Exception as e:  # DuckDB raises many error types; return them so the agent can fix its SQL
        return {"error": str(e).splitlines()[0][:500]}
    cols = [d[0] for d in cur.description]
    return {"columns": cols, "rows": [[jsonable(v) for v in r] for r in rows[:MAX_ROWS]],
            "truncated": len(rows) > MAX_ROWS}


@dataclass
class Trace:
    condition: str
    question_id: str
    answer: float | None = None
    explanation: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    turns: int = 0
    seconds: float = 0.0
    error: str | None = None


def _block(b: Any, key: str, default=None):
    return b.get(key, default) if isinstance(b, dict) else getattr(b, key, default)


def _execute(name: str, args: dict, engine: Engine, tools: SemanticTools, trace: Trace) -> dict:
    out = run_sql(engine, args.get("query", "")) if name == "run_sql" else tools.call(name, args)
    trace.tool_calls.append({"tool": name, "input": args,
                             "error": out.get("error") if isinstance(out, dict) else None})
    return out


def _submit(args: dict, trace: Trace, t0: float) -> Trace:
    trace.answer = float(args["value"])
    trace.explanation = args.get("explanation", "")
    trace.tool_calls.append({"tool": "submit_answer", "input": args})
    trace.seconds = time.time() - t0
    return trace


def provider_for(model: str) -> str:
    """Guess the API from the model name: claude-* is Anthropic, anything else OpenAI."""
    return "anthropic" if model.startswith("claude") else "openai"


def run_agent(client: Any, model: str, condition: str, question: dict, engine: Engine,
              tools: SemanticTools, max_tokens: int = 2048, provider: str | None = None) -> Trace:
    provider = provider or provider_for(model)
    system, tool_defs = build_setup(condition, engine, tools)
    trace = Trace(condition, question["id"])
    t0 = time.time()
    try:
        if provider == "openai":
            _openai_loop(client, model, system, tool_defs, question, engine, tools, trace, t0, max_tokens)
        else:
            _anthropic_loop(client, model, system, tool_defs, question, engine, tools, trace, t0, max_tokens)
        if trace.answer is not None:
            return trace
    except Exception as e:  # network or API errors are recorded, not fatal to the whole run
        trace.error = f"{type(e).__name__}: {e}"
    trace.seconds = time.time() - t0
    return trace


def _anthropic_loop(client, model, system, tool_defs, question, engine, tools, trace, t0, max_tokens) -> None:
    """Anthropic Messages API: tool_use blocks in, tool_result blocks back."""
    messages: list[dict] = [{"role": "user", "content": question["question"]}]
    for _ in range(MAX_TURNS):
        resp = client.messages.create(model=model, max_tokens=max_tokens, system=system,
                                      tools=tool_defs, messages=messages)
        trace.turns += 1
        usage = _block(resp, "usage")
        trace.input_tokens += _block(usage, "input_tokens", 0) or 0
        trace.output_tokens += _block(usage, "output_tokens", 0) or 0
        content = _block(resp, "content", [])
        messages.append({"role": "assistant", "content": content})
        results = []
        for b in content:
            if _block(b, "type") != "tool_use":
                continue
            name, args, tid = _block(b, "name"), _block(b, "input") or {}, _block(b, "id")
            if name == "submit_answer":
                _submit(args, trace, t0)
                return
            out = _execute(name, args, engine, tools, trace)
            results.append({"type": "tool_result", "tool_use_id": tid,
                            "content": json.dumps(out, default=str)[:20_000]})
        if not results:
            trace.error = "agent stopped without calling submit_answer"
            return
        messages.append({"role": "user", "content": results})
    trace.error = f"no answer after {MAX_TURNS} turns"


def _openai_loop(client, model, system, tool_defs, question, engine, tools, trace, t0, max_tokens) -> None:
    """OpenAI Chat Completions API: function tools, tool_calls in, role=tool messages back."""
    fn_tools = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                  "parameters": t["input_schema"]}} for t in tool_defs]
    messages: list[dict] = [{"role": "system", "content": system},
                            {"role": "user", "content": question["question"]}]
    for _ in range(MAX_TURNS):
        resp = client.chat.completions.create(model=model, messages=messages, tools=fn_tools,
                                              max_completion_tokens=max_tokens)
        trace.turns += 1
        usage = _block(resp, "usage")
        trace.input_tokens += _block(usage, "prompt_tokens", 0) or 0
        trace.output_tokens += _block(usage, "completion_tokens", 0) or 0
        msg = _block(_block(resp, "choices")[0], "message")
        calls = _block(msg, "tool_calls") or []
        messages.append({"role": "assistant", "content": _block(msg, "content"),
                         "tool_calls": [{"id": _block(c, "id"), "type": "function",
                                         "function": {"name": _block(_block(c, "function"), "name"),
                                                      "arguments": _block(_block(c, "function"), "arguments")}}
                                        for c in calls] or None})
        if not calls:
            trace.error = "agent stopped without calling submit_answer"
            return
        for c in calls:
            fn = _block(c, "function")
            name = _block(fn, "name")
            try:
                args = json.loads(_block(fn, "arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            if name == "submit_answer":
                _submit(args, trace, t0)
                return
            out = _execute(name, args, engine, tools, trace)
            messages.append({"role": "tool", "tool_call_id": _block(c, "id"),
                             "content": json.dumps(out, default=str)[:20_000]})
    trace.error = f"no answer after {MAX_TURNS} turns"
