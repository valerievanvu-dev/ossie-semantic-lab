# Project 2: semantic drift, shown with real numbers

Four everyday questions. Three teams each write a plausible query, and each makes one
judgment call differently. The fourth answer comes from the Ossie model.

```bash
uv run lab-drift            # prints the comparison
uv run lab-drift --html     # also writes report.html (open it in a browser)
```

| Question | Spread between answers | Biggest culprit |
|---|---|---|
| What was revenue in Q3 2026? | 96% apart | Sales reports bookings as revenue; Finance counts cash by payment date |
| How many customers do we have? | highest is 6.2x the lowest | Marketing counts every CRM account; Customer Success counts trials |
| What is our ARR? | highest is 3.4x the lowest | Free trials at list price; bookings instead of live subscriptions |
| What is our win rate in 2026? | 64% apart | Open deals in the denominator |

The official numbers aren't hand-written SQL. The compiler in `lab/compiler.py`
generates them from the model, so the definition exists in exactly one place.

## Using this in an interview or demo

The two-minute version: open `report.html`, pick the customers question, and say
*"Same company, same data, same afternoon. Four teams, four answers, and the highest is
six times the lowest. Nobody's wrong in their own head. A semantic layer means the
definition is written once and every tool, including AI agents, reads it."*

## Try next

- Add a scenario to `drift_demo/scenarios.py`, such as "What is our churn rate?".
- Change a definition in the model (for example, stop excluding test accounts) and
  rerun. The official number moves everywhere at once, which is the point.
