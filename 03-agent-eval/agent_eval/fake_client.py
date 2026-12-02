"""A scripted stand-in for the Anthropic client, used by ``--dry-run`` and the tests.

It lets you check the whole harness (prompting, tool loop, scoring, reports)
without an API key or any cost. Its answers are scripted, so a dry run says
nothing about how a real model performs:

* SQL conditions: run the question's ``check_sql`` through run_sql, then submit.
* ossie_tools: call list_metrics, then query_metrics with the gold metric, then submit.
"""

from __future__ import annotations

import itertools
import json
from types import SimpleNamespace


class FakeMessages:
    def __init__(self, questions: list[dict]):
        self.by_text = {q["question"]: q for q in questions}
        self.ids = itertools.count(1)

    def create(self, *, model, max_tokens, system, tools, messages, **_):
        q = self.by_text[messages[0]["content"]]
        tool_names = {t["name"] for t in tools}
        step = sum(1 for m in messages if m["role"] == "assistant")
        last = messages[-1]["content"] if step else None

        def use(name, args):
            return SimpleNamespace(content=[{"type": "tool_use", "id": f"t{next(self.ids)}", "name": name,
                                             "input": args}],
                                   usage=SimpleNamespace(input_tokens=1000, output_tokens=50), stop_reason="tool_use")

        def result_value():
            payload = json.loads(last[0]["content"])
            return payload["rows"][0][0]

        if "run_sql" in tool_names:
            if step == 0:
                return use("run_sql", {"query": q["check_sql"]})
            return use("submit_answer", {"value": result_value(), "explanation": "scripted"})
        if step == 0:
            return use("list_metrics", {})
        if step == 1:
            return use("query_metrics", {"metrics": [q["gold"]["metric"]], "filters": q["gold"].get("filters", [])})
        return use("submit_answer", {"value": result_value(), "explanation": "scripted"})


class FakeClient:
    def __init__(self, questions: list[dict]):
        self.messages = FakeMessages(questions)


class _FakeOpenAICompletions:
    """Same scripted policy, in the shape of OpenAI's Chat Completions API."""

    def __init__(self, questions: list[dict]):
        self.inner = FakeMessages(questions)

    def create(self, *, model, messages, tools, **_):
        # Translate the OpenAI transcript into the Anthropic shape the policy reads.
        user_q = next(m["content"] for m in messages if m["role"] == "user")
        converted: list[dict] = [{"role": "user", "content": user_q}]
        for m in messages[2:]:
            if m["role"] == "assistant":
                converted.append({"role": "assistant", "content": []})
            elif m["role"] == "tool":
                converted.append({"role": "user", "content": [{"type": "tool_result", "content": m["content"]}]})
        names = [{"name": t["function"]["name"]} for t in tools]
        step = self.inner.create(model=model, max_tokens=0, system="", tools=names, messages=converted)
        call = step.content[0]
        tool_call = SimpleNamespace(id=call["id"], type="function",
                                    function=SimpleNamespace(name=call["name"], arguments=json.dumps(call["input"])))
        message = SimpleNamespace(content=None, tool_calls=[tool_call])
        return SimpleNamespace(choices=[SimpleNamespace(message=message)],
                               usage=SimpleNamespace(prompt_tokens=1000, completion_tokens=50))


class FakeOpenAIClient:
    def __init__(self, questions: list[dict]):
        self.chat = SimpleNamespace(completions=_FakeOpenAICompletions(questions))
