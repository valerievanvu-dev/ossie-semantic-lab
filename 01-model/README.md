# Project 1: write and validate an Ossie model

**The model:** [`models/orbitly.ossie.yaml`](../models/orbitly.ossie.yaml) describes Orbitly,
a fictional B2B SaaS company. It has 5 datasets, 38 fields, 5 relationships and 16
metrics: revenue, recurring revenue (MRR and ARR), customers, and sales pipeline.

```bash
uv run lab-validate --report
```

```
OK  models/orbitly.ossie.yaml
  5 datasets, 38 fields, 5 relationships, 16 metrics
AI-readiness report
  model ai_context instructions : yes
  fields with descriptions      : 17/38
  metrics with ai_context       : 12/16
  ...
```

The validator runs three passes:

1. **Schema**: the official Ossie JSON schema (`vendor/ossie/ossie-schema.json`, copied
   from apache/ossie at commit `1969a97`).
2. **SDK**: Apache's own Python package loads it.
3. **Semantics**: checks the spec describes but a schema can't: names are unique, keys
   and relationships point at declared fields, metrics only reference what they're
   allowed to, fields don't aggregate.

The `--report` flag shows how well the model is described for AI agents, which matters
for Project 3.

## Things to notice in the model

- **Test-account exclusion lives in the metrics.** Every business metric has
  `NOT accounts.is_test` inside it, so no consumer can forget it.
- **`net_revenue` spans two tables.** It's paid invoices minus refunds. That's why the
  query engine computes each aggregate separately (see `lab/compiler.py`).
- **`ai_context`** at the model, dataset, field and metric level tells an AI that
  "customers" means `paying_customers`, "bookings" means `closed_won_amount`, and so on.
- **Two dataset-scoped metrics** (`invoice_count`, `opportunity_count`) show the other
  kind of metric Ossie supports.

## Try next

- Add a metric, such as `net_revenue_retention` or `logo_churn`, then validate it and
  query it with `uv run lab-query <metric>`.
- Break the model on purpose (a typo in a field name, `SUM()` inside a field) and watch
  the validator catch it.
- Validate Apache's examples: `uv run lab-validate path/to/ossie/examples/tpcds_semantic_model.yaml`.
