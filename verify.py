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
    checks.append((name, bool(ok), detail))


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

# 9. Reading each account: one amount, confidence, what it is primed for
from ci_engine.think import think  # noqa: E402
out = think(load(HERE / "synthetic/data", HERE / "sources/synthetic_csv.json"), AS_OF)
rd = out["_readings"]


def reading(acc_id):
    for r in rd.values():
        merged = next((f["detail"].split(", ") for f in r["flags"] if f["flag"] == "duplicates merged"), [])
        if r["account_id"] == acc_id or acc_id in merged:
            return r
    return None


for c in cases:
    if c["case_id"] in ("C17", "C18", "C19", "C20"):
        continue
    want = c["expected_primed_for"]
    for acc_id in [i for i in c["account_ids"].split(";") if i.startswith("acc_")][:3]:
        r = reading(acc_id)
        got = r["primed_for"] if r else ["missing"]
        check(f"{c['case_id']} primed for {want or 'nothing'}: {acc_id}", (want in got) if want else not got, f"got {got}")
c05 = rd[by_case["C05"]["account_ids"].split(";")[1]]
check("C05 company: what they said and positioning agree on consulting",
      c05["offers"][0]["offer"] == "consulting_retainer" and c05["offers"][0]["confidence"] == "medium",
      f"got {c05['offers'][:1]}")
c05p = rd[by_case["C05"]["account_ids"].split(";")[0]]
check("C05 person: evidence for the company, not a second amount",
      c05p["amount_gbp"] == 0 and c05p["evidence_for_company"], f"amount {c05p['amount_gbp']}")
c08 = rd[by_case["C08"]["account_ids"]]
check("C08 evidence disagrees is flagged", any(f["flag"] == "evidence disagrees" for f in c08["flags"]))
check("C04's 'no' feeling is read as negative", rd[by_case["C04"]["account_ids"]]["feeling"] == "negative")

# 10. Ask why: gaps, patterns, positioning and relevance
gaps = out["gaps"]


def gaps_for(reason):
    return [g for g in gaps if g["reason"] == reason]


check("C12 not enough known", any(by_case["C12"]["account_ids"] in g["accounts"] for g in gaps_for("not enough known")))
cluster = set(by_case["C13"]["account_ids"].split(";")) - {"..."}
pattern = [g for g in gaps_for("a pattern across the basket") if g["subjects"] == ["deep tech commercialisation"]]
check("C13 pattern found around deep tech commercialisation", pattern and pattern[0]["count"] >= 45,
      f"got {[(g['subjects'], g['count']) for g in gaps_for('a pattern across the basket')]}")
check("no pattern invented from noise", len(gaps_for("a pattern across the basket")) <= 2,
      f"{len(gaps_for('a pattern across the basket'))} patterns")
check("C18 revenue operations: positioning you can't serve",
      any(g["subjects"] == ["revenue operations"] for g in gaps_for("positioning you can't serve")))
check("C17 deep tech: you and your audience heading different ways",
      any(g["subjects"][0] == "deep tech commercialisation" for g in gaps_for("you and your audience are heading different ways")))
check("C19 privacy: reaction without positioning",
      any(g["subjects"] == ["privacy as a moat"] for g in gaps_for("reaction without positioning")))
c20 = set(by_case["C20"]["account_ids"].split(";"))
one_way = gaps_for("people who engage but never hear back")
check("C20 the eight one-way commenters lead the list", one_way and set(one_way[0]["accounts"][:8]) == c20)
c16 = by_case["C16"]["account_ids"].split(";")
check("C16 warm introduction found", any(g["accounts"] == [c16[1], c16[0]] for g in gaps_for("warm introduction")))
check("relevance falls as the audience moves away", out["relevance"]["now"] < out["relevance"]["before"],
      f"now {out['relevance']['now']}, before {out['relevance']['before']}")

# 11. Hours are part of the resource stack: measured from behaviour when no limit is set
seen = out["result"]["standing"]["hours_you_have_been_giving"]
check("no hours set: none assumed", out["result"]["target"]["hours_per_week"] is None
      and out["result"]["plan"]["free_hours_per_year"] is None)
check("hours measured from what the business did", seen["per_week"] > 0 and seen["from_actions_in_last_weeks"].get("post", 0) > 0,
      f"got {seen}")
check("demand ahead of delivery set against the hours shown",
      any(g["reason"] == "demand ahead of delivery" and "you've been giving" in g["detail"] for g in gaps))

passed = sum(ok for _, ok, _ in checks)
for name, ok, detail in checks:
    print(("PASS " if ok else "FAIL ") + name + (f"  ({detail})" if detail and not ok else ""))
print(f"\n{passed} of {len(checks)} checks passed")
