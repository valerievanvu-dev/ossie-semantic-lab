"""Generate a deterministic synthetic dataset for "Orbitly", a fictional B2B SaaS company.

The data is shaped so that the classic sources of semantic drift exist in it:

* internal test accounts that should be excluded from every business metric,
* free trials that carry a list-price MRR but pay nothing,
* open and void invoices next to paid ones,
* refunds recorded in their own table,
* sales opportunities whose "won" amounts differ from what is actually billed.

Everything is generated from a fixed seed, so every run produces identical data.
"""

from __future__ import annotations

import argparse
import random
from datetime import date, timedelta
from pathlib import Path

import duckdb

SEED = 42
AS_OF = date(2026, 11, 30)          # the "today" of the dataset
START = date(2025, 1, 1)
N_ACCOUNTS = 420
N_TEST_ACCOUNTS = 12

REGIONS = [("North America", 0.45), ("EMEA", 0.30), ("APAC", 0.18), ("LATAM", 0.07)]
INDUSTRIES = ["Fintech", "Healthcare", "Retail", "Logistics", "Media", "Education", "Manufacturing", "Software"]
SEGMENTS = [("SMB", 0.55), ("Mid-Market", 0.32), ("Enterprise", 0.13)]
OWNERS = ["Avery Chen", "Jordan Patel", "Sam Rivera", "Taylor Brooks", "Morgan Lee", "Riley Nguyen"]
PLANS = {  # plan -> list MRR in USD by segment
    "Starter": {"SMB": 199, "Mid-Market": 399, "Enterprise": 799},
    "Growth": {"SMB": 599, "Mid-Market": 1_499, "Enterprise": 2_999},
    "Enterprise": {"SMB": 1_999, "Mid-Market": 4_999, "Enterprise": 12_500},
}
PLAN_MIX = {"SMB": [0.65, 0.30, 0.05], "Mid-Market": [0.25, 0.55, 0.20], "Enterprise": [0.05, 0.35, 0.60]}

DEFAULT_DB = Path(__file__).resolve().parent.parent / "data" / "orbitly.duckdb"


def _pick(rng: random.Random, weighted: list[tuple[str, float]]) -> str:
    return rng.choices([w[0] for w in weighted], weights=[w[1] for w in weighted])[0]


def _rand_date(rng: random.Random, lo: date, hi: date) -> date:
    return lo + timedelta(days=rng.randint(0, (hi - lo).days))


def _add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    day = min(d.day, 28)
    return date(d.year + y, m + 1, day)


def generate(db_path: Path = DEFAULT_DB) -> Path:
    rng = random.Random(SEED)
    accounts, subs, invoices, refunds, opps = [], [], [], [], []
    sub_id = inv_id = ref_id = opp_id = 0

    total = N_ACCOUNTS + N_TEST_ACCOUNTS
    for acct_id in range(1, total + 1):
        is_test = acct_id > N_ACCOUNTS
        segment = "Mid-Market" if is_test else _pick(rng, SEGMENTS)
        region = "North America" if is_test else _pick(rng, REGIONS)
        industry = "Software" if is_test else rng.choice(INDUSTRIES)
        owner = rng.choice(OWNERS)
        created = _rand_date(rng, START - timedelta(days=365), AS_OF - timedelta(days=20))
        name = f"Orbitly QA {acct_id - N_ACCOUNTS}" if is_test else f"Customer {acct_id:04d}"
        accounts.append((acct_id, name, industry, region, segment, created, is_test, owner))

        # --- New-business opportunity --------------------------------------------------
        opp_id += 1
        opp_created = max(created, START - timedelta(days=200))
        cycle = {"SMB": 21, "Mid-Market": 45, "Enterprise": 90}[segment]
        close = opp_created + timedelta(days=rng.randint(cycle // 2, cycle * 2))
        if not is_test and rng.random() < 0.16:
            # An in-flight prospect: the deal opened recently and is still open.
            opp_created = AS_OF - timedelta(days=rng.randint(5, 80))
            close = AS_OF + timedelta(days=rng.randint(10, 120))
        plan = "Growth" if is_test else rng.choices(list(PLANS), weights=PLAN_MIX[segment])[0]
        list_mrr = PLANS[plan][segment]
        if is_test:
            stage, won = "Closed Won", True
        elif close > AS_OF:
            stage, won = rng.choice(["Prospecting", "Discovery", "Proposal", "Negotiation"]), False
        else:
            won = rng.random() < {"SMB": 0.34, "Mid-Market": 0.27, "Enterprise": 0.22}[segment]
            stage = "Closed Won" if won else "Closed Lost"
        # Sales books annual contract value, often before discounts are finalised.
        opp_amount = round(list_mrr * 12 * rng.uniform(0.95, 1.15), 2)
        opps.append((opp_id, acct_id, owner, stage, opp_amount, opp_created, close, "New Business"))

        # Some prospects run a free trial while the deal is open.
        if not won and not is_test and stage not in ("Closed Lost",) and rng.random() < 0.45:
            sub_id += 1
            t_start = max(opp_created, AS_OF - timedelta(days=rng.randint(1, 13)))
            subs.append((sub_id, acct_id, plan, "monthly", float(list_mrr), "trialing", True, t_start, None))
        if not won:
            continue

        # --- Subscription ---------------------------------------------------------------
        sub_id += 1
        billing = "annual" if (not is_test and segment != "SMB" and rng.random() < 0.6) else "monthly"
        discount = rng.uniform(0.0, 0.2) if billing == "annual" else rng.uniform(0.0, 0.05)
        mrr = round(list_mrr * (1 - discount), 2)
        s_start = close + timedelta(days=rng.randint(0, 10))
        cancel_p = {"SMB": 0.30, "Mid-Market": 0.16, "Enterprise": 0.08}[segment]
        s_end = None
        status = "active"
        if not is_test and s_start < AS_OF - timedelta(days=60) and rng.random() < cancel_p:
            s_end = _rand_date(rng, s_start + timedelta(days=45), AS_OF)
            status = "cancelled"
        if s_start > AS_OF:
            continue
        subs.append((sub_id, acct_id, plan, billing, mrr, status, False, s_start, s_end))

        # --- Invoices --------------------------------------------------------------------
        step = 12 if billing == "annual" else 1
        k = 0
        while True:
            inv_date = _add_months(s_start, k * step)
            if inv_date > AS_OF or (s_end and inv_date >= s_end):
                break
            inv_id += 1
            amount = round(mrr * step, 2)
            age = (AS_OF - inv_date).days
            r = rng.random()
            if age < 25 and r < 0.45:
                inv_status, paid_at = "open", None
            elif r < 0.03:
                inv_status, paid_at = "void", None
            else:
                inv_status = "paid"
                paid_at = inv_date + timedelta(days=rng.randint(0, 40 if billing == "annual" else 12))
                if paid_at > AS_OF:
                    inv_status, paid_at = "open", None
            invoices.append((inv_id, acct_id, sub_id, inv_date, amount, inv_status, paid_at))
            if inv_status == "paid" and rng.random() < 0.04:
                ref_id += 1
                frac = 1.0 if rng.random() < 0.4 else round(rng.uniform(0.2, 0.6), 2)
                r_date = paid_at + timedelta(days=rng.randint(3, 30))
                if r_date <= AS_OF:
                    refunds.append((ref_id, inv_id, r_date, round(amount * frac, 2), rng.choice(
                        ["billing error", "service credit", "cancellation", "duplicate charge"])))
            k += 1

        # --- Expansion opportunities ----------------------------------------------------
        if not is_test and status == "active" and s_start < AS_OF - timedelta(days=45) and rng.random() < 0.35:
            opp_id += 1
            e_created = _rand_date(rng, s_start + timedelta(days=30), AS_OF)
            e_close = e_created + timedelta(days=rng.randint(10, 60))
            if e_close > AS_OF:
                e_stage = rng.choice(["Discovery", "Proposal", "Negotiation"])
            else:
                e_stage = "Closed Won" if rng.random() < 0.55 else "Closed Lost"
            e_amount = round(mrr * 12 * rng.uniform(0.2, 0.6), 2)
            opps.append((opp_id, acct_id, owner, e_stage, e_amount, e_created, e_close, "Expansion"))

    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    con = duckdb.connect(str(db_path))
    con.execute("CREATE SCHEMA raw")
    con.execute("""CREATE TABLE raw.accounts (account_id INTEGER PRIMARY KEY, account_name VARCHAR, industry VARCHAR,
        region VARCHAR, segment VARCHAR, created_at DATE, is_test BOOLEAN, sales_owner VARCHAR)""")
    con.execute("""CREATE TABLE raw.subscriptions (subscription_id INTEGER PRIMARY KEY, account_id INTEGER, plan VARCHAR,
        billing_period VARCHAR, mrr_usd DECIMAL(12,2), status VARCHAR, is_trial BOOLEAN, start_date DATE, end_date DATE)""")
    con.execute("""CREATE TABLE raw.invoices (invoice_id INTEGER PRIMARY KEY, account_id INTEGER, subscription_id INTEGER,
        invoice_date DATE, amount_usd DECIMAL(12,2), status VARCHAR, paid_at DATE)""")
    con.execute("""CREATE TABLE raw.refunds (refund_id INTEGER PRIMARY KEY, invoice_id INTEGER, refund_date DATE,
        amount_usd DECIMAL(12,2), reason VARCHAR)""")
    con.execute("""CREATE TABLE raw.opportunities (opportunity_id INTEGER PRIMARY KEY, account_id INTEGER, owner VARCHAR,
        stage VARCHAR, amount_usd DECIMAL(12,2), created_date DATE, close_date DATE, deal_type VARCHAR)""")
    for table, rows in [("accounts", accounts), ("subscriptions", subs), ("invoices", invoices),
                        ("refunds", refunds), ("opportunities", opps)]:
        if rows:
            ph = ", ".join("?" * len(rows[0]))
            con.executemany(f"INSERT INTO raw.{table} VALUES ({ph})", rows)
    con.close()
    return db_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DEFAULT_DB)
    args = parser.parse_args()
    path = generate(args.out)
    con = duckdb.connect(str(path), read_only=True)
    for t in ["accounts", "subscriptions", "invoices", "refunds", "opportunities"]:
        n = con.execute(f"SELECT COUNT(*) FROM raw.{t}").fetchone()[0]
        print(f"raw.{t:<14} {n:>6} rows")
    print(f"Wrote {path}")


if __name__ == "__main__":
    main()
