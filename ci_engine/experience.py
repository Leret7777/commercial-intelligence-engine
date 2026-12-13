"""Experience in place of churn.

Churn is what an account's amount falling to zero looks like after the fact. The cause
always shows up earlier, in the experience. This module scores each customer's
experience from facts, tells a slow slide from a sudden break, and prices the revenue at
risk against the target.

Facts used, in two groups (each scored 0 to 10, weighted equally where there is data):
  value received  how much the account engages now, compared with its own early months
  relationship    how quickly they reply now compared with before, and the tone of what they write
Delivery and service facts (late orders, support tickets) are a third group the design
calls for; they are used when a source provides them as events of kind "delivery" or
"support", and skipped when it doesn't.

The weights and the chances below are settings, not learned values. The design says the
outcomes record should set them once there is enough history.
"""
from collections import defaultdict
from datetime import timedelta

from .basket import is_recurring

WINDOW_DAYS = 90            # recent window, compared with the account's first 90 days
MIN_BASELINE_EVENTS = 6     # fewer than this in the first 90 days: not enough to judge engagement
SLIDE_AT_OR_BELOW = 6.0     # an overall score at or below this is a slide
CHANCE_OF_LOSING = {"sudden break": 0.8, "slow slide": 0.4, "healthy": 0.05}
CONCENTRATED_SHARE = 0.10   # an account worth this share of the target or more is flagged whatever its chance
ENDING_PHRASES = ["notice to end", "end the retainer", "terminate", "not renewing", "cancel our",
                  "cancel the contract"]
COLD_PHRASES = ["per our agreement", "as per the contract", "kindly note", "as previously stated"]
NEGATIVE_PHRASES = ["disappointed", "not useful", "unacceptable", "waste", "frustrated"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def _per_month(events, start, end):
    days = max(1, (end - start).days)
    return sum(1 for e in events if start <= e.time < end) * 30 / days


def _value_score(engage, as_of):
    """Engagement now against the account's own first 90 days."""
    if not engage:
        return None, None
    first = min(e.time for e in engage)
    base_end = first + timedelta(days=WINDOW_DAYS)
    if (as_of - first).days < 2 * WINDOW_DAYS:
        return None, None
    base_events = [e for e in engage if e.time < base_end]
    if len(base_events) < MIN_BASELINE_EVENTS:
        return None, None
    base = _per_month(engage, first, base_end)
    now = _per_month(engage, as_of - timedelta(days=WINDOW_DAYS), as_of)
    score = round(min(10.0, 10 * now / base), 1)
    reason = (f"engagement {now:.1f} a month now against {base:.1f} a month in its first three months"
              f" (from {MONTHS[first.month - 1]} {first.year})")
    return score, reason


def _relationship_score(convos, as_of):
    """Reply times now against before, and the tone of recent messages."""
    timed = [e for e in convos if e.reply_hours is not None]
    recent_cut = as_of - timedelta(days=60)
    before = [e.reply_hours for e in timed if e.time < recent_cut]
    recent = [e.reply_hours for e in timed if e.time >= recent_cut]
    texts = " ".join((e.text or "").lower() for e in convos if e.time >= recent_cut)
    if len(before) < 2 or not recent:
        return None, None
    base, now = sum(before) / len(before), sum(recent) / len(recent)
    score = 10.0 if now <= 2 * base else 10 * (2 * base) / now
    reasons = [f"replies take {now:.0f} hours now against {base:.0f} before"]
    cold = [p for p in COLD_PHRASES if p in texts]
    neg = [p for p in NEGATIVE_PHRASES if p in texts]
    if cold or neg:
        score -= 3 * (len(cold) + len(neg))
        reasons.append("tone turned " + ("cold" if cold else "negative") + f" (\"{(cold + neg)[0]}\")")
    return round(max(0.0, min(10.0, score)), 1), "; ".join(reasons)


def _service_score(service, as_of):
    """Delivery and support problems in the recent window, if a source provides them."""
    if not service:
        return None, None
    recent = [e for e in service if (as_of - e.time).days <= WINDOW_DAYS]
    score = round(max(0.0, 10 - 2 * len(recent)), 1)
    return score, f"{len(recent)} delivery or support problems in the last three months"


def _silent(b, ev, as_of):
    """A customer of at least three months who pays but has gone quiet: silence is a signal too."""
    if not b.last_payment:
        return False
    first_seen = min((e.time for e in ev), default=as_of)
    if (as_of - first_seen).days < WINDOW_DAYS:
        return False
    recent = [e for e in ev if e.kind in ("engage", "attention", "conversation")
              and (as_of - e.time).days <= WINDOW_DAYS]
    return not recent


def _annual_value(b, catalogue):
    recurring = [o for o in b.offers if is_recurring(o, catalogue)]
    value = sum(catalogue[o]["price_gbp"] * 12 for o in recurring)
    if not recurring:
        value = b.paid_12m
    return round(value, 2)


def score(data, basket, as_of, target_gbp, leaving_ids=()):
    """Score every customer. Returns the ranked accounts at risk and the totals."""
    catalogue = data.target["catalogue"]
    by_acc = defaultdict(list)
    for e in data.events:
        by_acc[e.account_id].append(e)
    contacts = defaultdict(list)
    for acc_id, b in basket.items():
        if b.account.company_id:
            contacts[b.account.company_id].append(acc_id)

    rows = []
    for acc_id, b in basket.items():
        if b.stage != "customer" or b.account.type == "person" and b.account.company_id in basket \
                and basket[b.account.company_id].stage == "customer":
            continue  # contacts at a customer company are scored with their company
        ev = list(by_acc.get(acc_id, []))
        for c in contacts.get(acc_id, []):
            ev += by_acc.get(c, [])
        engage = [e for e in ev if e.kind in ("engage", "attention")]
        convos = [e for e in ev if e.kind == "conversation"]
        service = [e for e in ev if e.kind in ("delivery", "support")]
        groups = {}
        for name, (s, why) in (("value_received", _value_score(engage, as_of)),
                               ("relationship", _relationship_score(convos, as_of)),
                               ("delivery_and_service", _service_score(service, as_of))):
            if s is not None:
                groups[name] = {"score": s, "why": why}
        said = " ".join((e.text or "").lower() for e in convos if (as_of - e.time).days <= 60)
        ending = next((p for p in ENDING_PHRASES if p in said), None)

        overall = round(sum(g["score"] for g in groups.values()) / len(groups), 1) if groups else None
        if ending:
            status, cause = "sudden break", f"they have said they are leaving (\"{ending}\")"
        elif overall is None and _silent(b, ev, as_of):
            status, cause = "slow slide", "paying, but no engagement or replies in the last three months"
        elif overall is None:
            status, cause = "not enough data", "too little history to judge"
        elif overall <= SLIDE_AT_OR_BELOW:
            worst = min(groups.items(), key=lambda kv: kv[1]["score"])
            status, cause = "slow slide", worst[1]["why"]
        else:
            status, cause = "healthy", "nothing wrong"

        value = _annual_value(b, catalogue)
        chance = CHANCE_OF_LOSING.get(status)
        already_out = acc_id in leaving_ids
        rows.append({
            "account_id": acc_id, "name": b.account.name or acc_id, "type": b.account.type,
            "experience_score": overall, "groups": groups, "status": status, "cause": cause,
            "annual_value_gbp": value,
            "chance_of_losing": chance,
            "revenue_at_risk_gbp": round(value * chance, 2) if chance is not None else None,
            "share_of_target": round(value / target_gbp, 3) if target_gbp else None,
            "already_left_out_of_expected": already_out,
        })

    at_risk = [r for r in rows if r["status"] in ("sudden break", "slow slide")
               or (r["share_of_target"] or 0) >= CONCENTRATED_SHARE and r["status"] != "healthy"]
    at_risk.sort(key=lambda r: -(r["revenue_at_risk_gbp"] or 0))
    further = sum(r["revenue_at_risk_gbp"] or 0 for r in at_risk if not r["already_left_out_of_expected"])
    concentrated = [r["account_id"] for r in rows if (r["share_of_target"] or 0) >= CONCENTRATED_SHARE]
    counts = defaultdict(int)
    for r in rows:
        counts[r["status"]] += 1
    return {
        "customers_scored": len(rows),
        "counts": dict(counts),
        "at_risk": at_risk,
        "revenue_at_risk_gbp": round(further, 2),
        "concentrated_accounts": concentrated,
        "all": rows,
        "settings": {"window_days": WINDOW_DAYS, "slide_at_or_below": SLIDE_AT_OR_BELOW,
                     "chance_of_losing": CHANCE_OF_LOSING, "concentrated_share": CONCENTRATED_SHARE,
                     "note": "Chances and weights are settings until the outcomes record can set them."},
    }
