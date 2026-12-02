"""Four everyday questions, each answered by three teams and by the Ossie model.

Every team query below is plausible. Each was written by someone competent who
made one reasonable-sounding choice differently. That is what semantic drift
looks like in practice.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class TeamAnswer:
    team: str
    label: str        # what the team calls the number
    sql: str
    drift: str        # the one decision that differs from the official definition


@dataclass
class Scenario:
    key: str
    question: str
    metric: str                              # official Ossie metric
    filters: list[dict] = field(default_factory=list)
    unit: str = "usd"                        # usd, count or pct
    teams: list[TeamAnswer] = field(default_factory=list)


Q3 = ["2026-07-01", "2026-09-30"]
YTD = ["2026-01-01", "2026-11-30"]

SCENARIOS: list[Scenario] = [
    Scenario(
        key="revenue",
        question="What was revenue in Q3 2026?",
        metric="net_revenue",
        filters=[{"field": "invoices.invoice_date", "op": "between", "value": Q3}],
        teams=[
            TeamAnswer(
                "Sales", "Q3 revenue (closed won)",
                """SELECT SUM(amount_usd)
FROM raw.opportunities
WHERE stage = 'Closed Won'
  AND close_date BETWEEN '2026-07-01' AND '2026-09-30'""",
                "Reports bookings (annual contract value of deals signed) as revenue, including test accounts.",
            ),
            TeamAnswer(
                "Finance", "Q3 cash collected",
                """SELECT SUM(i.amount_usd)
FROM raw.invoices i
JOIN raw.accounts a USING (account_id)
WHERE i.status = 'paid' AND NOT a.is_test
  AND i.paid_at BETWEEN '2026-07-01' AND '2026-09-30'""",
                "Dates revenue by when cash arrived (paid_at), not invoice date, and ignores refunds.",
            ),
            TeamAnswer(
                "Marketing", "Q3 revenue",
                """SELECT SUM(amount_usd)
FROM raw.invoices
WHERE status = 'paid'
  AND invoice_date BETWEEN '2026-07-01' AND '2026-09-30'""",
                "Forgets to exclude internal test accounts and ignores refunds.",
            ),
        ],
    ),
    Scenario(
        key="customers",
        question="How many customers do we have?",
        metric="paying_customers",
        unit="count",
        teams=[
            TeamAnswer(
                "Customer Success", "Active customers",
                """SELECT COUNT(DISTINCT account_id)
FROM raw.subscriptions
WHERE status IN ('active', 'trialing')""",
                "Counts free trials and test accounts as customers.",
            ),
            TeamAnswer(
                "Marketing", "Customer accounts",
                """SELECT COUNT(*)
FROM raw.accounts
WHERE NOT is_test""",
                "Counts every account in the CRM, including prospects who never bought.",
            ),
            TeamAnswer(
                "Finance", "Billed customers (Nov)",
                """SELECT COUNT(DISTINCT i.account_id)
FROM raw.invoices i
JOIN raw.accounts a USING (account_id)
WHERE NOT a.is_test AND i.status <> 'void'
  AND i.invoice_date BETWEEN '2026-11-01' AND '2026-11-30'""",
                "Counts accounts invoiced this month, which misses annual payers billed in other months.",
            ),
        ],
    ),
    Scenario(
        key="arr",
        question="What is our ARR?",
        metric="arr",
        teams=[
            TeamAnswer(
                "Sales", "ARR (bookings, last 12 months)",
                """SELECT SUM(amount_usd)
FROM raw.opportunities
WHERE stage = 'Closed Won'
  AND close_date BETWEEN '2025-12-01' AND '2026-11-30'""",
                "Adds up closed-won contract values (bookings), not what is actually billed and still active.",
            ),
            TeamAnswer(
                "Customer Success", "ARR (all live subscriptions)",
                """SELECT 12 * SUM(mrr_usd)
FROM raw.subscriptions
WHERE status IN ('active', 'trialing')""",
                "Includes free trials at list price, plus test accounts.",
            ),
            TeamAnswer(
                "Board deck", "ARR",
                """SELECT 12 * SUM(s.mrr_usd)
FROM raw.subscriptions s
WHERE s.status = 'active' AND NOT s.is_trial""",
                "Right logic, but forgets to exclude internal test accounts.",
            ),
        ],
    ),
    Scenario(
        key="win_rate",
        question="What is our win rate in 2026?",
        metric="win_rate",
        unit="pct",
        filters=[{"field": "opportunities.close_date", "op": "between", "value": YTD}],
        teams=[
            TeamAnswer(
                "Sales leadership", "Win rate",
                """SELECT CAST(COUNT(*) FILTER (WHERE stage = 'Closed Won') AS DOUBLE) / COUNT(*)
FROM raw.opportunities
WHERE created_date BETWEEN '2026-01-01' AND '2026-11-30'""",
                "Divides by all deals created this year, including ones still open, and includes test accounts.",
            ),
            TeamAnswer(
                "RevOps", "Win rate (closed deals)",
                """SELECT CAST(COUNT(*) FILTER (WHERE stage = 'Closed Won') AS DOUBLE)
     / COUNT(*) FILTER (WHERE stage IN ('Closed Won', 'Closed Lost'))
FROM raw.opportunities
WHERE close_date BETWEEN '2026-01-01' AND '2026-11-30'""",
                "Right logic, but includes internal test accounts, which are always 'won'.",
            ),
            TeamAnswer(
                "Marketing", "Lead-to-win rate",
                """SELECT CAST(COUNT(*) FILTER (WHERE o.stage = 'Closed Won') AS DOUBLE)
     / (SELECT COUNT(*) FROM raw.accounts WHERE NOT is_test)
FROM raw.opportunities o
JOIN raw.accounts a USING (account_id)
WHERE NOT a.is_test""",
                "Divides all-time wins by every account ever created: a funnel metric, not a win rate.",
            ),
        ],
    ),
]
