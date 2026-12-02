# Project 3: does a semantic model make an AI agent more accurate?

An AI agent (Claude or an OpenAI model) answers 20 business questions about Orbitly,
each with one numeric answer, under three conditions:

| Condition | What the agent gets |
|---|---|
| `schema_only` | The raw table definitions, 3 sample rows per table, and a `run_sql` tool |
| `with_ossie` | The same, plus the whole Ossie model in the prompt |
| `ossie_tools` | No SQL. Semantic-layer tools: `list_metrics`, `describe_metric`, `list_dimensions`, `query_metrics` (the same tools the MCP server in Project 4 serves) |

An answer is correct when it equals the official number up to rounding (whole dollars
or units, 3 decimals for ratios). A percentage tolerance would hide small definition
mistakes: in testing, an agent that netted refunds by refund date instead of invoice
date was only 0.02% off on Q3 revenue. 16 questions are
*definition-sensitive*: the right answer depends on a rule the raw tables don't reveal,
such as excluding test accounts, netting refunds, leaving out trials, or knowing that
"bookings" isn't revenue. 4 are straightforward.

**Trustworthy gold answers:** every gold answer comes from the model, and the test suite
checks each one against a hand-written SQL query (`check_sql` in `questions.yaml`).
A bug in the compiler can't quietly move the goalposts.

## Run it

```bash
# OpenAI (Chat Completions API with function tools)
export OPENAI_API_KEY=sk-...
uv run lab-eval --provider openai                 # default model gpt-6.2-sol
uv run lab-eval --model gpt-6.2-astra             # the provider is guessed from the model name

# Anthropic
export ANTHROPIC_API_KEY=sk-ant-...
uv run lab-eval                                   # default model claude-sonnet-5-5

uv run lab-eval --questions q01,q03,q05 --repeats 3
uv run lab-eval --dry-run --provider openai       # no key, no cost: checks the harness only
```

Both providers get the same prompts, tools and scoring, so you can compare models
from different companies on the same 20 questions. Each full run is 60 agent
conversations (20 questions x 3 conditions).

Each run writes `results/<timestamp>/` with every trace (`results.jsonl`), a summary
table (`summary.md`) and a shareable chart (`report.html`). Token totals are printed so
you can work out the cost from current API pricing. The full run is about 60
conversations of a few turns each. The `with_ossie` prompt is the longest, at roughly
19,000 characters.

> So far the harness has only been checked with `--dry-run` (scripted answers, in both
> the Anthropic and OpenAI API shapes). Real accuracy numbers come from your first run.

## What to look for, and what to write up

- **Accuracy by condition and by question kind.** The interesting comparison is the
  definition-sensitive column.
- **Failure modes in `results.jsonl`.** Did the agent forget `is_test`? Use `paid_at`
  instead of `invoice_date`? Report bookings as revenue? These make the best paragraphs
  in a write-up.
- **Cost versus accuracy.** `ossie_tools` sends a much shorter prompt than `with_ossie`.
- **Repeat runs** (`--repeats 3`) to separate signal from model randomness before you
  publish a number.

A good post title: *"I gave Claude 20 questions about a SaaS company. A semantic model
took it from X% to Y%."*
