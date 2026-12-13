"""Check the engine against the answers it was never shown.

Run:  python3 verify.py
Reads synthetic/truth/ (which the engine never reads) and compares.
"""
import csv
from datetime import datetime, timedelta
from pathlib import Path

from ci_engine.normalise import load
from ci_engine.reality import run

HERE = Path(__file__).parent
AS_OF = datetime(2026, 12, 8, 23, 59, 59)
data = load(HERE / "synthetic/data", HERE / "sources/synthetic_csv.json")
result, basket = run(data, AS_OF)
checks = []


def check(name, ok, detail=""):
    checks.append((name, ok, detail))


def stage_of(acc_id):
    for b in basket.values():
        if b.account.id == acc_id or acc_id in b.account.merged_ids:
            return b
    return None


# 1. Stages for planted cases
cases = list(csv.DictReader(open(HERE / "synthetic/truth/planted_cases.csv")))
for c in cases:
    expected = c["expected_stage"]
    if not expected:
        continue
    for acc_id in [i for i in c["account_ids"].split(";") if i != "..."]:
        b = stage_of(acc_id)
        got = b.stage if b else "missing"
        check(f"{c['case_id']} stage of {acc_id}", got == expected, f"expected {expected}, got {got}")

# 2. Pause versus exit
by_case = {c["case_id"]: c for c in cases}
for cid, want in [("C03", "pause"), ("C04", "exit"), ("C10", "exit")]:
    b = stage_of(by_case[cid]["account_ids"].split(";")[0])
    check(f"{cid} {want}", b.after_cancel == want, f"got {b.after_cancel or 'none'}")

# 3. Stale label caught
b = stage_of(by_case["C10"]["account_ids"])
check("C10 stale CRM label flagged", b.stale_label)

# 4. Feeling
for cid, want in [("C06", "positive"), ("C11", "negative")]:
    b = stage_of(by_case[cid]["account_ids"])
    check(f"{cid} feeling {want}", b.feeling == want, f"got {b.feeling}")

# 5. Sudden break caught: the leaving client is left out of expected revenue
leaving = [lv["account_id"] for lv in result["standing"]["recurring_leaving"]]
c02_company = by_case["C02"]["account_ids"].split(";")[0]
check("C02 termination notice caught", c02_company in leaving, f"leaving: {leaving}")
c14_company = by_case["C14"]["account_ids"].split(";")[0]
check("C14 healthy client not flagged", c14_company not in leaving)

# 6. Experience in place of churn
exp = {a["account_id"]: a for a in result["experience"]["at_risk"]}
from ci_engine.experience import score as _score
_all = {r["account_id"]: r for r in _score(data, basket, AS_OF, data.target["target_gbp"],
        {lv["account_id"] for lv in result["standing"]["recurring_leaving"]})["all"]}
for cid, want in [("C01", "slow slide"), ("C02", "sudden break"), ("C08", "slow slide"), ("C14", "healthy")]:
    acc = by_case[cid]["account_ids"].split(";")[0]
    got = _all.get(acc, {}).get("status", "not scored")
    check(f"{cid} experience: {want}", got == want, f"got {got}")
check("C02 not double counted as further risk", exp[c02_company]["already_left_out_of_expected"])
check("C14 healthy client not in the at-risk list", c14_company not in exp)

# 7. Duplicates
truth = list(csv.DictReader(open(HERE / "synthetic/truth/accounts_truth.csv")))
true_pairs = {(r["account_id"], r["duplicate_of"]) for r in truth if r["duplicate_of"]}
found = {(m, b.account.id) for b in basket.values() for m in b.account.merged_ids}
check("all duplicates merged", true_pairs <= found, f"missed {len(true_pairs - found)}")
check("no wrong merges", found <= true_pairs, f"wrong {len(found - true_pairs)}")

# 8. Revenue, worked out separately from the raw file
raw = 0.0
for row in csv.DictReader(open(HERE / "synthetic/data/events.csv")):
    if row["event_type"] in ("payment", "purchase") and row["amount"] and row["occurred_at"]:
        t = datetime.fromisoformat(row["occurred_at"])
        if AS_OF - timedelta(days=365) <= t <= AS_OF:
            raw += float(row["amount"].replace("£", ""))
engine = result["standing"]["revenue_last_12m"]
check("revenue matches independent sum", abs(raw - engine) < 50,
      f"engine £{engine:,.2f}, independent £{raw:,.2f} (payments with no time are estimated by the engine)")

passed = sum(ok for _, ok, _ in checks)
for name, ok, detail in checks:
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
print(f"\n{passed} of {len(checks)} checks passed")
