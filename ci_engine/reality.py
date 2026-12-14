"""The reality check: where the business stands, which routes close the gap, and a verdict.

Every number here is calculated from the data and the target file; nothing is guessed.
Routes with no evidence in the data are listed as untested, never counted toward the plan.
"""
import math
from collections import Counter, defaultdict
from datetime import timedelta

from .basket import is_recurring, offer_for

GROWTH_CAP = 2.0   # a tested route is assumed able to grow to at most this multiple of today's volume
NOT_AMBITIOUS = 1.5  # if the evidence could carry this multiple of the target, the target is too low
ENDING_PHRASES = ["notice to end", "end the retainer", "terminate", "not renewing", "cancel our",
                  "cancel the contract"]


def annual_value(spec):
    return spec["price_gbp"] * (12 if "month" in spec["unit"] else 1)


def annual_hours(spec):
    return spec["hours_per_unit"] * (12 if "month" in spec["unit"] else 1)


def standing(data, basket, as_of):
    cat = data.target["catalogue"]
    year_ago = as_of - timedelta(days=365)
    revenue_12m = defaultdict(float)
    units_12m = Counter()
    for e in data.events:
        if e.kind == "payment" and e.amount and e.time >= year_ago:
            o = offer_for(e, cat)
            revenue_12m[o] += e.amount
            units_12m[o] += 1
    # recurring customers who have said they are leaving: their revenue is not expected next year
    contacts = defaultdict(list)
    for acc_id, b in basket.items():
        if b.account.company_id:
            contacts[b.account.company_id].append(acc_id)
    recent = defaultdict(list)
    for e in data.events:
        if e.kind == "conversation" and (as_of - e.time).days <= 60:
            recent[e.account_id].append(e.text.lower())
    active, leaving = Counter(), []
    for acc_id, b in basket.items():
        if b.stage != "customer":
            continue
        said = " ".join(t for a in [acc_id] + contacts.get(acc_id, []) for t in recent.get(a, []))
        ending = any(p in said for p in ENDING_PHRASES)
        for o in b.offers:
            if is_recurring(o, cat):
                if ending:
                    leaving.append({"account_id": acc_id, "name": b.account.name, "offer": o,
                                    "annual_gbp": cat[o]["price_gbp"] * 12})
                else:
                    active[o] += 1
    run_rate = sum(active[o] * cat[o]["price_gbp"] * 12 for o in active)
    one_off = sum(v for o, v in revenue_12m.items() if o in cat and not is_recurring(o, cat))
    committed_hours = sum(active[o] * annual_hours(cat[o]) for o in active)
    return {
        "as_of": as_of.date().isoformat(),
        "revenue_last_12m": round(sum(revenue_12m.values()), 2),
        "revenue_by_offer": {k: round(v, 2) for k, v in sorted(revenue_12m.items(), key=lambda x: -x[1])},
        "active_recurring": dict(active),
        "one_off_units_12m": {o: units_12m[o] for o in units_12m if o in cat and not is_recurring(o, cat)},
        "recurring_run_rate": round(run_rate, 2),
        "recurring_leaving": leaving,
        "one_off_last_12m": round(one_off, 2),
        "expected_next_year": round(run_rate + one_off, 2),
        "committed_hours_per_year": committed_hours,
    }


def routes(data, stand):
    t, cat = data.target, data.target["catalogue"]
    gap = max(0.0, t["target_gbp"] - stand["expected_next_year"])
    hours_set = t.get("hours_per_week") is not None
    # Hours are a hard limit only when the business set them. Otherwise nothing is cut for hours:
    # the plan says how many it needs, and the message sets that against the hours you've been giving.
    free_hours = t["hours_per_week"] * 52 - stand["committed_hours_per_year"] if hours_set else float("inf")
    rows = []
    for key, spec in cat.items():
        recurring = "month" in spec["unit"]
        current = stand["active_recurring"].get(key, 0) if recurring else stand["one_off_units_12m"].get(key, 0)
        cap = math.floor(current * GROWTH_CAP)
        if key == "consulting_retainer" and "max_consulting_clients" in t:
            cap = min(cap, t["max_consulting_clients"]) if current else t["max_consulting_clients"]
        extra_units = max(0, cap - current)
        value, hours = annual_value(spec), annual_hours(spec)
        alone_units = math.ceil(gap / value) if value else None
        rows.append({
            "route": key, "unit": spec["unit"], "price_gbp": spec["price_gbp"],
            "tested": current > 0, "current_units": current, "evidence_cap": cap,
            "extra_units_possible": extra_units,
            "value_per_hour": round(value / hours, 2) if hours else None,
            "alone_units_needed": alone_units,
            "alone_hours_needed": (alone_units or 0) * hours,
            "alone_fits_hours": ((alone_units or 0) * hours <= free_hours) if hours_set else None,
        })

    # the evidence-based mix: tested routes only, best value per hour first, within the hours
    remaining, hours_left, mix = gap, free_hours, []
    tested = sorted([r for r in rows if r["tested"] and r["extra_units_possible"] > 0],
                    key=lambda r: -(r["value_per_hour"] or 1e9))
    for r in tested:
        if remaining <= 0:
            break
        spec = cat[r["route"]]
        value, hours = annual_value(spec), annual_hours(spec)
        units = min(r["extra_units_possible"], math.ceil(remaining / value))
        if hours and hours_set:
            units = min(units, int(hours_left // hours))
        if units <= 0:
            continue
        mix.append({"route": r["route"], "extra_units": units, "adds_gbp": units * value,
                    "hours": units * hours})
        remaining -= units * value
        hours_left -= units * hours

    # the most the evidence could carry if every tested route grew to its cap within the hours
    max_extra, h = 0.0, free_hours
    for r in tested:
        spec = cat[r["route"]]
        value, hours = annual_value(spec), annual_hours(spec)
        units = r["extra_units_possible"] if not (hours and hours_set) else min(r["extra_units_possible"], int(h // hours))
        max_extra += units * value
        h -= units * hours

    # untested routes that could fill what is left, within the hours left
    fill = []
    if remaining > 0:
        for r in [r for r in rows if not r["tested"]]:
            spec = cat[r["route"]]
            value, hours = annual_value(spec), annual_hours(spec)
            units = math.ceil(remaining / value)
            if units * hours <= hours_left:
                fill.append({"route": r["route"], "units_needed": units, "hours": units * hours})
        fill.sort(key=lambda f: f["units_needed"])   # fewest sales needed first
    mix_hours = sum(m["hours"] for m in mix)
    return {"gap": round(gap, 2), "hours_limit": "set by you" if hours_set else "none set: measured from what you do",
            "free_hours_per_year": free_hours if hours_set else None, "routes": rows, "mix": mix,
            "mix_hours_per_year": mix_hours,
            "left_after_mix": round(max(0, remaining), 2),
            "hours_left_after_mix": hours_left if hours_set else None,
            "max_extra_from_evidence": round(max_extra, 2), "untested_that_could_fill": fill[:3]}


def verdict(data, stand, plan):
    target = data.target["target_gbp"]
    best = stand["expected_next_year"] + plan["max_extra_from_evidence"]
    if plan["left_after_mix"] > 0:
        return "too ambitious on current evidence"
    if best >= target * NOT_AMBITIOUS:
        return "not ambitious enough"
    return "realistic"


def basket_summary(basket, stand, data):
    stages = Counter(b.stage for b in basket.values())
    reached = sum(n for s, n in stages.items() if s != "not_yet_reached")
    feelings = Counter(b.feeling for b in basket.values() if b.feeling != "unknown")
    return {
        "stages": dict(stages),
        "former_customers_paused": sum(1 for b in basket.values() if b.after_cancel == "pause"),
        "former_customers_exited": sum(1 for b in basket.values() if b.after_cancel == "exit"),
        "stale_crm_labels": sum(1 for b in basket.values() if b.stale_label),
        "feelings": dict(feelings),
        "reached_accounts": reached,
        "revenue_per_reached_account_now": round(stand["revenue_last_12m"] / reached, 2) if reached else None,
        "revenue_per_reached_account_needed": round(data.target["target_gbp"] / reached, 2) if reached else None,
    }


def run(data, as_of=None, ask=None, keep_all=False):
    """ask: a plugged-in model (see reader.py) to explain why each at-risk customer is at risk.
    None means the word list answers. keep_all keeps every scored customer in the result."""
    from datetime import datetime
    from .basket import build
    as_of = as_of or datetime.now()
    future = [e for e in data.events if e.time > as_of]
    if future:
        data.issues["future_dated_ignored"] = len(future)
        data.events = [e for e in data.events if e.time <= as_of]
    basket = build(data, as_of)
    stand = standing(data, basket, as_of)
    plan = routes(data, stand)
    from .capacity import observed
    stand["hours_you_have_been_giving"] = observed(data, as_of, stand["committed_hours_per_year"])
    from .experience import score as score_experience
    leaving = {lv["account_id"] for lv in stand["recurring_leaving"]}
    exp = score_experience(data, basket, as_of, data.target["target_gbp"], leaving)
    from .reader import explain
    exp["why_answered_by"] = explain(data, basket, exp["at_risk"], as_of, ask)
    if not keep_all:
        exp.pop("all")
    result = {
        "target": {"target_gbp": data.target["target_gbp"], "period": data.target["period"],
                   "hours_per_week": data.target.get("hours_per_week")},
        "standing": stand,
        "basket": basket_summary(basket, stand, data),
        "plan": plan,
        "verdict": verdict(data, stand, plan),
        "experience": exp,
        "data_cleaning": data.issues,
        "assumptions": {
            "tested_route_growth_cap": GROWTH_CAP,
            "prices": data.target.get("catalogue_note", ""),
            "recurring_customer_window_days": 45,
        },
    }
    return result, basket


def gbp(n):
    return f"£{n:,.0f}"


def action_text(r):
    """The one message a person would receive."""
    t, s, p, b = r["target"], r["standing"], r["plan"], r["basket"]
    lines = [
        f"Target: {gbp(t['target_gbp'])} in {t['period']}. Verdict: {r['verdict']}"
        + (" (not reachable with what the data shows sells today)." if r["verdict"].startswith("too ambitious") else "."),
        f"From what you already have, expect about {gbp(s['expected_next_year'])} "
        f"(recurring {gbp(s['recurring_run_rate'])}, one-off {gbp(s['one_off_last_12m'])}). "
        f"Gap: {gbp(p['gap'])}.",
    ]
    seen = s["hours_you_have_been_giving"]
    if t.get("hours_per_week") is not None:
        lines.append(f"Hours: {t['hours_per_week']} a week; {s['committed_hours_per_year']:.0f} of "
                     f"{t['hours_per_week'] * 52} a year already go to current clients, "
                     f"leaving {p['free_hours_per_year']:.0f}.")
    else:
        clients = (s["committed_hours_per_year"] + p["mix_hours_per_year"]) / 52
        total = clients + seen["on_content_and_audience_per_week"]
        lines.append(f"Hours: you set no limit, so they are measured from what you did in the last 12 weeks: about "
                     f"{seen['per_week']:.0f} a week ({seen['on_clients_per_week']:.0f} on clients, "
                     f"{seen['on_content_and_audience_per_week']:.0f} on content and your audience). The plan below needs "
                     f"about {clients:.0f} a week for clients and sales, plus your content: about {total:.0f} in all.")
    for lv in s.get("recurring_leaving", []):
        lines.append(f"Warning: {lv['name'] or lv['account_id']} has said they are ending their "
                     f"{lv['offer'].replace('_', ' ')} ({gbp(lv['annual_gbp'])} a year). "
                     f"It is left out of the expected revenue.")
    x = r.get("experience")
    if x and x["at_risk"]:
        slides = x["counts"].get("slow slide", 0)
        breaks = x["counts"].get("sudden break", 0)
        line = (f"Experience: {slides} customer{'s' if slides != 1 else ''} sliding, {breaks} breaking"
                f" (of {x['customers_scored']} scored).")
        if x["revenue_at_risk_gbp"]:
            line += f" A further {gbp(x['revenue_at_risk_gbp'])} a year is at risk beyond any client already leaving."
        top = next((a for a in x["at_risk"] if a["status"] == "slow slide"), None)
        if top:
            why = top.get("why", {})
            if why and why.get("by") != "word list":
                line += f" Biggest slide: {top['name']}. Why: {why['reason']}"
            else:
                line += f" Biggest slide: {top['name']}, {top['cause']}."
        lines.append(line)
    if p["mix"]:
        parts = [f"{m['extra_units']} more {m['route'].replace('_', ' ')} (+{gbp(m['adds_gbp'])}, "
                 f"{m['hours']:.0f} h)" for m in p["mix"]]
        lines.append("Start with: " + "; ".join(parts) + ".")
    if p["left_after_mix"] > 0:
        lines.append(f"That leaves {gbp(p['left_after_mix'])} the evidence can't cover.")
        if p["untested_that_could_fill"]:
            opts = [f"{f['units_needed']} × {f['route'].replace('_', ' ')} (about {f['hours'] / 52:.0f} hours a week)"
                    for f in p["untested_that_could_fill"]]
            lines.append("To make the target reachable, one of these has to become true: " + "; ".join(opts) +
                         ". None has sold yet, so the first step is one small sale of one of them."
                         + (" Their prices are placeholders." if r["assumptions"].get("prices") else ""))
        else:
            lines.append("No single untested route fills it in the hours left: "
                         "the target needs more hours, higher prices or a lower number.")
    lines.append(
        f"Basket: {b['reached_accounts']} accounts reached, worth {gbp(b['revenue_per_reached_account_now'])} "
        f"each a year now; the target needs {gbp(b['revenue_per_reached_account_needed'])} each. "
        f"Stages: " + ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in sorted(b["stages"].items())) + ".")
    return "\n".join(lines)
