"""The model at the helm: it reads everything the code has worked out and decides the actions;
the code checks every choice and prices it against the target.

  context(...)  everything the brain needs, as one JSON-ready dict. The same for any model:
                the engine's own (when it runs on its own) or someone's agent (through MCP).
  decide(...)   asks the plugged-in model, with brain/INSTRUCTIONS.md as its standing instruction.
  check(...)    the code's side: every choice must be an allowed action on real accounts, subjects,
                routes and evidence. Each is then priced from the data, in money a year against
                the gap and in hours, using the learned weights. The set is cut to the hours free.

The model never produces a number that reaches the target. It chooses and explains; the code counts.
"""
import json
from datetime import timedelta
from pathlib import Path

from .learning import START_CHANCE

BRAIN = (Path(__file__).parent / "brain" / "INSTRUCTIONS.md").read_text()
MAX_ACTIONS = 8
CHECK_AFTER_DAYS = 56
PER_MONTH_MAX = 50
UPSELL_SHARE = 0.25    # an upsell adds this share of what the customer pays now (a setting)

# The only actions the brain may choose: what each needs, and its hours (settings).
CATALOGUE = {
    # on accounts
    "fix_the_cause": {"needs": ["accounts"], "hours_each": 2, "for": "at risk: fix the cause the experience score names"},
    "keep_value_coming": {"needs": ["accounts"], "hours_each": 0.5, "for": "renew: a pause, not an exit; no discount"},
    "offer_more": {"needs": ["accounts"], "hours_each": 1, "for": "upsell: more of what a healthy customer buys"},
    "offer_another_product": {"needs": ["accounts", "offer"], "hours_each": 1, "for": "cross-sell: an offer they don't have yet"},
    "reach_out": {"needs": ["accounts"], "hours_each": 0.75, "for": "acquire: contact an account whose evidence points to an offer"},
    "ask_for_introduction": {"needs": ["accounts"], "hours_each": 0.5, "for": "warm introduction: ask the close tie to introduce you"},
    "get_information": {"needs": ["accounts"], "hours_each": 0.25, "for": "not enough known: find the missing details"},
    "find_out_why": {"needs": ["accounts"], "hours_each": 0.5, "for": "evidence disagrees or nothing moves: ask why first"},
    "engage_back": {"needs": ["accounts", "per_month"], "hours_each": 0.1, "for": "comment on the posts of people on the one-way list"},
    # on what the business publishes and gives attention to
    "post_more": {"needs": ["subject", "per_month"], "hours_each": 1.5, "for": "more posts on a subject you already post about"},
    "start_posting": {"needs": ["subject", "per_month"], "hours_each": 1.5, "for": "start posting on a subject your audience is moving to"},
    "post_less": {"needs": ["subject", "per_month"], "hours_each": 1.5, "for": "fewer posts on a subject; frees hours"},
    "join_the_conversation": {"needs": ["subject", "per_month"], "hours_each": 0.1, "for": "comment on your audience's posts on a subject"},
    # on what the business sells
    "build_offer": {"needs": ["subject"], "hours_each": 40, "for": "build an offer or partnership around a pattern or unserved positioning"},
    "pursue_route": {"needs": ["route"], "hours_each": None, "for": "sell the extra units of a route in the plan's mix"},
    "test_route": {"needs": ["route"], "hours_each": None, "for": "try one unit of an untested route before relying on it"},
    "fix_the_data": {"needs": ["gap"], "hours_each": 1, "for": "get missing data, correct the CRM, merge records"},
}


def _chance(learned, kind):
    return (learned or {}).get("by_kind", {}).get(kind, {}).get("chance_it_works", START_CHANCE.get(kind, 0.1))


def _calibration(learned, kind):
    return (learned or {}).get("by_kind", {}).get(kind, {}).get("calibration", 1.0)


def _brief(r):
    return {"account_id": r["account_id"], "name": r["name"], "type": r["type"], "stage": r["stage"],
            "feeling": r["feeling"], "amount_gbp": r["amount_gbp"], "confidence": r["confidence"],
            "offers": [{"offer": o["offer"], "amount_gbp": o["amount_gbp"], "confidence": o["confidence"],
                        "because": [e["source"] + ": " + e["says"] for e in o["evidence"]][:3]} for o in r["offers"][:3]],
            "primed_for": r["primed_for"], "flags": [f["flag"] for f in r["flags"]],
            "positioning": r["positioning"], "experience": r["experience"], "cost": r["cost"],
            "nos_on_record": len(r["nos"]), "company_id": r["company_id"],
            "pushes_company_toward": sorted({p["offer"] for p in r.get("evidence_for_company", [])}),
            "introduced_by": r.get("introduced_by")}


def context(result, readings, gaps, sig, learned=None, open_recs=None):
    plan, rs = result["plan"], list(readings.values())
    weight = {"high": 0.6, "medium": 0.3, "low": 0.1, None: 0}

    def top(label, n, key=lambda r: -r["amount_gbp"]):
        return [_brief(r) for r in sorted([r for r in rs if label in r["primed_for"]], key=key)[:n]]

    customers = [r["amount_gbp"] for r in rs if r["stage"] == "customer" and r["amount_gbp"]]
    routes = [{"id": f"route:{m['route']}", "route": m["route"], "tested": True, "extra_units_a_year": m["extra_units"],
               "adds_gbp": m["adds_gbp"], "hours": m["hours"]} for m in plan.get("mix", [])]
    routes += [{"id": f"route:{u['route']}", "route": u["route"], "tested": False,
                "units_needed_to_fill": u["units_needed"], "hours": u["hours"]}
               for u in plan.get("untested_that_could_fill", [])]
    return {
        "as_of": sig["as_of"],
        "target": {
            "target_gbp": result["target"]["target_gbp"], "period": result["target"]["period"],
            "verdict": result["verdict"], "expected_from_what_you_have_gbp": result["standing"]["expected_next_year"],
            "gap_gbp": plan["gap"], "hours_a_year_free": _hours_for_actions(result),
            "hours": _hours_note(result),
            "average_customer_value_gbp_a_year": round(sum(customers) / len(customers), 2) if customers else None,
            "value_per_engaged_person_gbp_a_year": sig["value_per_engaged_person_gbp"],
            "new_people_per_post_average": sig["new_people_per_post_now_average"],
        },
        "routes": routes,
        "route_mix_leaves_uncovered_gbp": plan.get("left_after_mix"),
        "gaps": gaps,
        "accounts": {
            "at_risk": top("at risk", 10, key=lambda r: -((r["experience"] or {}).get("revenue_at_risk_gbp") or 0)),
            "renew": top("renew", 8), "upsell": top("upsell", 8), "cross_sell": top("cross-sell", 8),
            "acquire": top("acquire", 15, key=lambda r: -r["amount_gbp"] * weight[r["confidence"]]),
            "warm_introduction": [b for b in top("warm introduction", 12) if b["type"] == "company"][:6],
            "not_now_count": sum(1 for r in rs if "not now" in r["primed_for"]),
        },
        "relevance": {"now": sig["relevance_now"], "before": sig["relevance_before"], "over_time": sig["relevance_over_time"]},
        "subjects": sig["subjects"][:15],
        "one_way": sig["one_way"][:10],
        "actions_you_can_choose": {k: {"needs": v["needs"], "hours_each": v["hours_each"], "for": v["for"]}
                                   for k, v in CATALOGUE.items()},
        "learned": learned or {},
        "open_recommendations": open_recs or [],
    }


def _hours_for_actions(result):
    """Hours a year the brain's actions may use. A hard limit when the business set its hours;
    otherwise what it has been giving beyond clients, stretched by capacity.STRETCH."""
    from .capacity import STRETCH
    plan, seen = result["plan"], result["standing"]["hours_you_have_been_giving"]
    if plan["free_hours_per_year"] is not None:
        return plan["free_hours_per_year"]
    return round(max(52, seen["on_content_and_audience_per_week"] * 52 * STRETCH + plan["mix_hours_per_year"]), 1)


def _hours_note(result):
    seen = result["standing"]["hours_you_have_been_giving"]
    if result["plan"]["free_hours_per_year"] is not None:
        return {"set_by_the_business": True, "per_week": result["target"]["hours_per_week"]}
    return {"set_by_the_business": False, "you_have_been_giving_per_week": seen["per_week"],
            "on_clients_per_week": seen["on_clients_per_week"],
            "on_content_and_audience_per_week": seen["on_content_and_audience_per_week"],
            "how": "measured from what the business did in the last 12 weeks; recommend what it will actually do",
            "plan_mix_needs_per_week": round(result["plan"]["mix_hours_per_year"] / 52, 1)}


def decide(ctx, ask):
    """Ask the plugged-in model for actions. Returns (choices, problem)."""
    prompt = "Here is everything the code has worked out. Decide the actions.\n\n" + json.dumps(ctx, default=str)
    try:
        raw = ask(prompt, system=BRAIN)
        return json.loads(raw[raw.index("{"):raw.rindex("}") + 1]).get("actions", []), None
    except Exception as err:
        from .reader import ModelRefused
        if isinstance(err, ModelRefused):
            return [], f"the model's service refused the request: {err}"
        return [], f"its reply couldn't be read: {type(err).__name__}"


def known_ids(ctx, readings):
    ids = {g["id"] for g in ctx["gaps"]} | {s["id"] for s in ctx["subjects"]} | {o["id"] for o in ctx["one_way"]}
    ids |= {r["id"] for r in ctx["routes"]}
    return ids | {f"account:{a}" for a in readings}


def check(choices, ctx, readings, catalogue, learned=None, as_of=None):
    """The code's side. Returns (accepted, rejected). Accepted actions carry their price and baseline."""
    subjects = {s["about"]: s for s in ctx["subjects"]}
    one_way = {o["account_id"]: o for o in ctx["one_way"]}
    routes = {r["route"]: r for r in ctx["routes"]}
    gaps = {g["id"]: g for g in ctx["gaps"]}
    ids, t = known_ids(ctx, readings), ctx["target"]
    per_person, per_customer = t["value_per_engaged_person_gbp_a_year"] or 0, t["average_customer_value_gbp_a_year"] or 0
    accepted, rejected, seen = [], [], set()

    def reject(c, why):
        rejected.append({"choice": c, "rejected_because": why})

    for c in (choices if isinstance(choices, list) else [])[:MAX_ACTIONS * 2]:
        if not isinstance(c, dict):
            reject(c, "not an action")
            continue
        kind = c.get("kind")
        spec = CATALOGUE.get(kind)
        if not spec:
            reject(c, f"'{kind}' is not an action it can choose")
            continue
        needs = spec["needs"]
        subject, offer, route = c.get("subject") or None, c.get("offer") or None, c.get("route") or None
        if route and route.startswith("route:"):
            route = route[6:]
        accounts = [a[8:] if a.startswith("account:") else a for a in (c.get("accounts") or []) if isinstance(a, str)]
        why = str(c.get("why") or "").strip()
        evidence = [e for e in (c.get("evidence") or []) if isinstance(e, str)]
        missing = [e for e in evidence if e not in ids]
        try:
            n = float(c["per_month"]) if c.get("per_month") is not None else None
        except (TypeError, ValueError):
            reject(c, "per_month is not a number")
            continue

        problem = None
        if not why:
            problem = "no reason given"
        elif not evidence or missing:
            problem = f"evidence not found: {missing}" if missing else "no evidence cited"
        elif "per_month" in needs and not (n and 0 < n <= PER_MONTH_MAX):
            problem = f"per_month must be between 0 and {PER_MONTH_MAX}"
        elif "subject" in needs and subject not in subjects:
            problem = f"subject '{subject}' is not in the data"
        elif "accounts" in needs and (not accounts or any(a not in readings for a in accounts)):
            problem = "accounts must be real account ids"
        elif kind == "engage_back" and any(a not in one_way for a in accounts):
            problem = "engage_back is for people on the one-way list"
        elif "offer" in needs and offer not in catalogue:
            problem = f"offer '{offer}' is not in the catalogue"
        elif "route" in needs and route not in routes:
            problem = f"route '{route}' is not in the plan"
        elif kind == "pursue_route" and not routes[route]["tested"]:
            problem = "that route is untested: use test_route"
        elif kind == "test_route" and routes[route]["tested"]:
            problem = "that route already sells: use pursue_route"
        elif kind == "fix_the_data" and not any(e in gaps for e in evidence):
            problem = "fix_the_data must cite the gap it fixes"
        elif kind in ("post_more", "start_posting", "post_less"):
            s = subjects[subject]
            if kind == "post_more" and not s["your_posts_now"]:
                problem = "you don't post about this yet: use start_posting"
            elif kind == "start_posting" and s["your_posts_now"]:
                problem = "you already post about this: use post_more"
            elif kind == "post_less" and n > max(1, round(s["your_posts_now"] / 3)):
                problem = "that's more posts than you make about it a month"
        key = (kind, subject, offer, route, tuple(sorted(accounts)))
        if not problem and key in seen:
            problem = "a repeat of another action"
        if problem:
            reject(c, problem)
            continue
        seen.add(key)

        chance, cal = _chance(learned, kind), _calibration(learned, kind)
        accs = [readings[a] for a in accounts]
        at_stake, basis = None, f"chance it works {chance:.0%}"
        if kind == "fix_the_cause":
            at_stake = sum((r["experience"] or {}).get("revenue_at_risk_gbp") or 0 for r in accs)
        elif kind == "keep_value_coming":
            at_stake = sum(r["amount_gbp"] for r in accs)
        elif kind == "offer_more":
            at_stake = sum(r["amount_gbp"] for r in accs) * UPSELL_SHARE
        elif kind == "offer_another_product":
            spec_o = catalogue[offer]
            at_stake = spec_o["price_gbp"] * (12 if "month" in spec_o["unit"] else 1) * len(accs)
        elif kind in ("reach_out", "ask_for_introduction"):
            at_stake = sum((r["offers"][0]["amount_gbp"] if r["offers"] else 0) for r in accs)
        elif kind in ("get_information", "find_out_why"):
            at_stake = sum(r["amount_gbp"] for r in accs)
        elif kind == "build_offer":
            group = max([g["count"] or 0 for g in ctx["gaps"] if subject in g["subjects"]] or [0])
            at_stake = group * per_customer
        elif kind == "pursue_route":
            at_stake = routes[route]["adds_gbp"]
        elif kind == "test_route":
            spec_o = catalogue.get(route, {})
            at_stake = spec_o.get("price_gbp", 0) * routes[route]["units_needed_to_fill"]

        if kind in ("get_information", "find_out_why", "fix_the_data", "test_route"):
            value = 0.0
            basis = "unlocks what is at stake; counted toward the target only once it does"
        elif kind == "engage_back":
            value = len(accs) * chance * per_customer
            basis = f"chance a one-way relationship becomes a customer {chance:.0%}"
        elif kind in ("post_more", "start_posting", "post_less"):
            s = subjects[subject]
            per_post = s.get("new_people_per_post_now")
            basis = "new people per post on this subject"
            if per_post is None:
                per_post, basis = t["new_people_per_post_average"] or 0, "your average new people per post (untested here)"
            value = n * 12 * per_post * cal * per_person * (-1 if kind == "post_less" else 1)
            if cal != 1.0:
                basis += f", adjusted by results so far (x{cal})"
        elif kind == "join_the_conversation":
            value = n * 12 * chance * per_person
            basis = f"share of comments that bring someone new {chance:.0%}"
        else:
            value = (at_stake or 0) * chance

        each = spec["hours_each"]
        if kind == "pursue_route":
            hours = routes[route]["hours"]
        elif kind == "test_route":
            hours = catalogue.get(route, {}).get("hours_per_unit", 0)
        elif "per_month" in needs:
            hours = n * 12 * each * (-1 if kind == "post_less" else 1)
        elif kind in ("build_offer", "fix_the_data"):
            hours = each
        else:
            hours = each * len(accs)
            if kind in ("offer_more", "offer_another_product", "reach_out", "ask_for_introduction"):
                hours += chance * sum(r["cost"]["hours_to_deliver_a_year"] for r in accs)
        accepted.append({
            "kind": kind, "subject": subject, "offer": offer, "route": route, "accounts": accounts or None,
            "per_month": n, "why": why[:500], "evidence": evidence,
            "value_gbp_a_year": round(value, 2), "at_stake_gbp": round(at_stake, 2) if at_stake is not None else None,
            "hours_a_year": round(hours, 1),
            "share_of_gap": round(value / t["gap_gbp"], 3) if t["gap_gbp"] else None,
            "worked_out_from": basis,
            "check_after": (as_of + timedelta(days=CHECK_AFTER_DAYS)).isoformat() if as_of else None,
            "expected": (_expected(kind, n, subjects.get(subject), one_way, accs, value, cal) if kind != "pursue_route"
                         else {"name": "units_sold", "planned_extra_a_year": routes[route]["extra_units_a_year"]}),
        })

    # keep within the hours free: drop the least valuable per hour until it fits
    def per_hour(a):
        return float("inf") if a["hours_a_year"] <= 0 else a["value_gbp_a_year"] / a["hours_a_year"]
    accepted.sort(key=per_hour, reverse=True)
    while accepted and sum(a["hours_a_year"] for a in accepted) > t["hours_a_year_free"]:
        reject(accepted.pop(), "over the hours free this year")
    for extra in accepted[MAX_ACTIONS:]:
        reject(extra, f"more than {MAX_ACTIONS} actions")
    accepted = sorted(accepted[:MAX_ACTIONS], key=lambda a: -a["value_gbp_a_year"])
    return accepted, rejected


def _expected(kind, n, s, one_way, accs, value, cal):
    if kind in ("post_more", "start_posting", "post_less"):
        return {"name": "new_people_per_post", "expected": round((s.get("new_people_per_post_now") or 0) * cal, 1),
                "baseline_posts_per_month": round(s["your_posts_now"] / 3, 1)}
    if kind == "join_the_conversation":
        return {"name": "your_reactions_on_subject", "expected": n}
    if kind == "engage_back":
        return {"name": "their_engagement_per_month",
                "baseline": {r["account_id"]: round(one_way[r["account_id"]]["engaged_with_your_posts"] / 3, 1) for r in accs}}
    if accs:
        return {"name": "account_change",
                "accounts": {r["account_id"]: {"stage": r["stage"], "amount_gbp": r["amount_gbp"]} for r in accs}}
    return {"name": "value", "expected": round(value, 2)}


def settings():
    return {"hours_each": {k: v["hours_each"] for k, v in CATALOGUE.items()},
            "starting_chance_it_works": START_CHANCE, "upsell_share": UPSELL_SHARE,
            "check_after_days": CHECK_AFTER_DAYS,
            "note": "Starting chances are replaced by results from the learning record as they come in."}
