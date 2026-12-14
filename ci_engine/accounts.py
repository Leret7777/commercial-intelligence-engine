"""Read every account: what it could bring toward the target, how sure we are, what it is
primed for, where it is positioning itself, and what it would cost to win and deliver.

The rules from the design, in code:
- One amount per account, with a confidence level.
- Evidence explains the amount; it never adds to it. Evidence that agrees raises confidence.
  Evidence that disagrees is a flag for the "ask why" step.
- Different sales do add up: each offer is a separate opportunity.
- A person's or agent's push toward a purchase is evidence for their company's amount, not a
  second amount, unless they pay for themselves.
- Positioning is read from actions, recent ones against older ones, and compared with the
  business's own.
- A "no" is evidence too: it is kept with the account.

Everything here is counting and matching, the same way every run. The brain reads the result.
"""
from collections import Counter, defaultdict
from datetime import timedelta
from statistics import median

from .basket import is_recurring, offer_for
from .signals import SIZE_WEIGHT, _overlap

POSITION_DAYS = 180           # positioning is read from this many days of actions
RECENT_DAYS = 84              # "now" for direction: the last 12 weeks against the 12 before
AGREE_RATIO = 2.0             # amounts within this factor of each other agree
PERSONAL_MAX_GBP = 500        # a person without a company is only counted for offers up to this a year
MIN_ACTIONS_FOR_POSITION = 5  # fewer actions than this: too little to read positioning
FIT_SHARE = 0.5               # share of an account's actions on an offer's subjects to count as positioning toward it
ENGAGED_MEMBERS_FOR_COMPANY = 3
CONFIDENCE = {1: "low", 2: "medium"}   # 3 or more agreeing sources: high
COST_TO_WIN_HOURS = {"acquire": 3, "upsell": 1, "cross-sell": 1, "renew": 0.5,
                     "warm introduction": 1, "at risk": 2}
FUNDED = {"seed", "series a", "series b", "series c", "series d"}


def annual_value(offer, catalogue):
    spec = catalogue.get(offer, {})
    price = spec.get("price_gbp", 0)
    return price * 12 if "month" in spec.get("unit", "") else price


def annual_hours(offer, catalogue):
    spec = catalogue.get(offer, {})
    h = spec.get("hours_per_unit", 0)
    return h * 12 if "month" in spec.get("unit", "") else h


def _mix(actions):
    w = Counter()
    for a in actions:
        if a.about:
            w[a.about] += SIZE_WEIGHT[a.size]
    t = sum(w.values())
    return {k: v / t for k, v in w.items()} if t else {}


def read(data, basket, experience_rows, actions, as_of):
    cat, hints = data.target["catalogue"], data.target.get("offer_hints", {})
    since = as_of - timedelta(days=POSITION_DAYS)
    recent = as_of - timedelta(days=RECENT_DAYS)
    by_who = defaultdict(list)
    for a in actions:
        if a.who != "self" and since <= a.time <= as_of:
            by_who[a.who].append(a)
    business_mix = _mix([a for a in actions if a.who == "self" and recent <= a.time <= as_of])

    members = defaultdict(list)
    for acc_id, b in basket.items():
        if b.account.company_id and b.account.company_id in basket:
            members[b.account.company_id].append(acc_id)

    paid_by_offer = defaultdict(lambda: defaultdict(float))
    year_ago = as_of - timedelta(days=365)
    for e in data.events:
        if e.kind == "payment" and e.amount and year_ago <= e.time <= as_of:
            paid_by_offer[e.account_id][offer_for(e, cat)] += e.amount

    nos = defaultdict(list)
    record_yes = defaultdict(list)
    for r in data.record:
        out = (r.get("outcome") or "").lower()
        if out in ("declined", "no_reply"):
            nos[r["account_id"]].append({"date": r.get("date"), "offer": r.get("offer"), "outcome": out,
                                         "channel": r.get("channel")})
        elif out in ("interested", "bought"):
            record_yes[r["account_id"]].append(r)

    exp = {r["account_id"]: r for r in experience_rows}
    close_ties = {r["to"] for r in data.relationships
                  if r.get("from") in {a for a, x in data.accounts.items() if x.type == "self"}
                  and (r.get("strength") or "").lower() == "close"}

    # what paying companies look like, for lookalikes
    paying_companies = [b for b in basket.values() if b.account.type == "company" and b.stage == "customer"]
    paying_industries = {b.account.industry for b in paying_companies if b.account.industry}
    company_values = [sum(annual_value(o, cat) for o in b.offers if o in cat) for b in paying_companies]
    lookalike_value = round(median(company_values), 2) if company_values else 0
    lookalike_offer = Counter(o for b in paying_companies for o in b.offers if o in cat).most_common(1)
    lookalike_offer = lookalike_offer[0][0] if lookalike_offer else None

    readings = {}
    for acc_id, b in basket.items():
        acc = b.account
        is_company = acc.type == "company"
        group = list(by_who.get(acc_id, []))
        if is_company:
            for m in members.get(acc_id, []):
                group += by_who.get(m, [])
        has_company = bool(acc.company_id and acc.company_id in basket)

        # positioning: where its actions go, now against before
        mix = _mix(group)
        mix_now = _mix([a for a in group if a.time >= recent])
        mix_before = _mix([a for a in group if a.time < recent])
        enough = len(group) >= MIN_ACTIONS_FOR_POSITION
        moving_toward = sorted([k for k in mix_now if mix_now[k] - mix_before.get(k, 0) >= 0.15 and mix_before],
                               key=lambda k: -(mix_now[k] - mix_before.get(k, 0)))
        positioning = {
            "top": [{"about": k, "share": round(v, 2)} for k, v in sorted(mix.items(), key=lambda kv: -kv[1])[:3]],
            "moving_toward": moving_toward[:3],
            "relevance_to_you": _overlap(mix, business_mix) if enough else None,
            "actions_read": len(group),
        }

        # evidence, per offer
        ev = defaultdict(list)

        def add(offer, amount, source, says):
            ev[offer].append({"offer": offer, "amount": round(amount, 2), "source": source, "says": says})

        if b.stage == "customer":
            for offer, paid in paid_by_offer.get(acc_id, {}).items():
                if offer in cat:
                    amount = annual_value(offer, cat) if is_recurring(offer, cat) else paid
                    add(offer, amount, "payments", f"paid £{paid:,.0f} in the last 12 months")
        if b.after_cancel == "pause":
            for offer in b.offers:
                if offer in cat and is_recurring(offer, cat):
                    add(offer, annual_value(offer, cat), "pauses", "pays again after each pause and keeps engaging")
        for r in record_yes.get(acc_id, []):
            if r.get("offer") in cat:
                add(r["offer"], annual_value(r["offer"], cat), "record",
                    f"{r.get('outcome')} after {r.get('action')} on {r.get('date')}")

        own_or_members = group if is_company else by_who.get(acc_id, [])
        personal = not is_company and not has_company
        push = []   # a person's or agent's push toward an offer: evidence for their company, not their own amount
        texts = [(a.text or "") for a in own_or_members
                 if a.kind not in ("like", "comment", "payment", "cancel") and a.text]
        for offer, h in hints.items():
            if offer not in cat:
                continue
            value = annual_value(offer, cat)
            if personal and value > PERSONAL_MAX_GBP:
                continue
            reasons = []
            hit = next((t for t in texts for w in h.get("words", []) if w in t.lower()), None)
            if hit:
                reasons.append(("what they said", f"\"{hit[:120]}\""))
            if h.get("research") and sum(1 for a in own_or_members if a.kind in
                                         ("repo_read", "readme_fetch", "clone", "page_view")) >= 3:
                reasons.append(("research", "keeps reading the repos or pages"))
            subj = set(h.get("subjects", []))
            if enough and subj and sum(v for k, v in mix.items() if k in subj) >= FIT_SHARE:
                reasons.append(("positioning", f"most of their actions are about {', '.join(sorted(subj & set(mix)))}"))
            for source, says in reasons:
                if is_company or personal:
                    add(offer, value, source, says)
                else:
                    push.append({"offer": offer, "source": source, "says": says})

        if is_company and b.stage == "not_yet_reached" and lookalike_offer:
            funded = (acc.funding or "").lower() in FUNDED
            if (acc.added_via == "target_list" or acc.industry in paying_industries) and funded:
                add(lookalike_offer, lookalike_value, "lookalike",
                    "looks like your paying companies" + (" (added from your target list)" if acc.added_via == "target_list" else ""))

        silent = is_company and b.stage == "customer" and not any(
            a.kind not in ("payment", "cancel") for a in group if a.time >= as_of - timedelta(days=90))
        if silent:
            for offer in list(ev):
                if any(e["source"] == "payments" for e in ev[offer]):
                    add(offer, 0, "behaviour", "nobody there has engaged, opened or replied in 90 days")

        # combine: agreeing evidence raises confidence; disagreeing evidence is a flag
        offers, flags = [], []
        for offer, items in ev.items():
            amounts = [i["amount"] for i in items]
            sources = {i["source"] for i in items}
            paid = [i["amount"] for i in items if i["source"] == "payments"]
            hi, lo = max(amounts), min(amounts)
            if hi > 0 and (lo == 0 or hi / lo > AGREE_RATIO):
                amount = paid[0] if paid else median(amounts)
                conf = "low"
                flags.append({"flag": "evidence disagrees", "offer": offer,
                              "detail": "; ".join(f"{i['source']} says £{i['amount']:,.0f}" for i in items)})
            else:
                amount = median(amounts)
                conf = CONFIDENCE.get(len(sources), "high")
            offers.append({"offer": offer, "amount_gbp": round(amount, 2), "confidence": conf,
                           "evidence": items})
        offers.sort(key=lambda o: -o["amount_gbp"])
        amount = round(sum(o["amount_gbp"] for o in offers), 2)

        if is_company and not (acc.industry and acc.size and acc.funding) and \
                (group or b.stage != "not_yet_reached"):
            flags.append({"flag": "not enough known", "detail": "industry, size or funding missing"})
        if b.stale_label:
            flags.append({"flag": "stale CRM label", "detail": f"CRM says {acc.crm_stage}; behaviour says {b.stage}"})
        if acc.merged_ids:
            flags.append({"flag": "duplicates merged", "detail": ", ".join(acc.merged_ids)})

        readings[acc_id] = {
            "account_id": acc_id, "name": acc.name or acc_id, "type": acc.type, "stage": b.stage,
            "feeling": b.feeling, "company_id": acc.company_id if has_company else None,
            "amount_gbp": amount, "confidence": offers[0]["confidence"] if offers else None,
            "offers": offers, "flags": flags, "nos": nos.get(acc_id, []),
            "positioning": positioning,
            "experience": ({k: exp[acc_id][k] for k in ("status", "experience_score", "cause", "revenue_at_risk_gbp")}
                           if acc_id in exp else None),
            "primed_for": [], "via": None, "close_tie": acc_id in close_ties,
            "evidence_for_company": push,
        }

    # primed for, from behaviour and experience
    for acc_id, r in readings.items():
        b, acc = basket[acc_id], basket[acc_id].account
        labels, x = r["primed_for"], r["experience"]
        # offers that point to a new sale; for a person on their own, positioning alone isn't enough
        sales_offers = [o for o in r["offers"]
                        if all(e["source"] not in ("payments", "pauses") for e in o["evidence"])
                        and (acc.type != "person" or r["company_id"] or
                             any(e["source"] != "positioning" for e in o["evidence"]))]
        never_paid = not b.offers
        engaged_members = sum(1 for m in members.get(acc_id, []) if readings[m]["positioning"]["actions_read"])
        if x and x["status"] in ("slow slide", "sudden break"):
            labels.append("at risk")
        if b.after_cancel == "pause":
            labels.append("renew")
        if b.stage == "former_customer" and b.after_cancel == "exit" and b.feeling == "negative":
            labels.append("not now")
        if b.stage == "customer" and x and x["status"] == "healthy":
            labels.append("upsell")
        if b.stage == "customer" and any(o["offer"] not in b.offers for o in sales_offers):
            labels.append("cross-sell")
        no_power = acc.type == "person" and not r["company_id"] and never_paid
        if no_power and b.feeling in ("positive", "negative") and r["positioning"]["actions_read"] >= 10:
            labels.append("not now")
        elif b.stage in ("not_yet_reached", "audience", "prospect") and b.feeling != "negative":
            if sales_offers or engaged_members >= ENGAGED_MEMBERS_FOR_COMPANY:
                labels.append("acquire")
            elif acc.type in ("person", "agent") and r["company_id"] and r["evidence_for_company"]:
                labels.append("acquire")
        for m in members.get(acc_id, []):
            if readings[m]["close_tie"] and b.stage in ("not_yet_reached", "audience", "prospect"):
                labels.append("warm introduction")
                r["introduced_by"] = m
                readings[m]["primed_for"].append("warm introduction")
                readings[m]["introduces"] = acc_id
                break

    # contacts at a customer company carry the company's customer labels
    for acc_id, r in readings.items():
        comp = r["company_id"]
        if comp and basket[comp].stage == "customer":
            for label in readings[comp]["primed_for"]:
                if label in ("at risk", "upsell", "cross-sell", "renew") and label not in r["primed_for"]:
                    r["primed_for"].append(label)
                    r["via"] = comp
        r["primed_for"] = list(dict.fromkeys(r["primed_for"]))

    # cost to win and deliver, beside every amount
    for r in readings.values():
        win = max((COST_TO_WIN_HOURS.get(l, 0) for l in r["primed_for"]), default=0)
        deliver = sum(annual_hours(o["offer"], cat) for o in r["offers"])
        money = sum(cat.get(o["offer"], {}).get("cost_gbp_per_unit", 0) *
                    (12 if "month" in cat.get(o["offer"], {}).get("unit", "") else 1) for o in r["offers"])
        hours = win + deliver
        r["cost"] = {"hours_to_win": win, "hours_to_deliver_a_year": deliver, "money_to_deliver_gbp": money,
                     "value_per_hour_gbp": round(r["amount_gbp"] / hours, 2) if hours and r["amount_gbp"] else None}
    return readings


def summary(readings, target_gbp):
    by_conf = Counter()
    for r in readings.values():
        for o in r["offers"]:
            by_conf[o["confidence"]] += o["amount_gbp"]
    labels = Counter(l for r in readings.values() for l in r["primed_for"])
    flags = Counter(f["flag"] for r in readings.values() for f in r["flags"])
    return {"basket_amount_by_confidence_gbp": {k: round(v, 2) for k, v in by_conf.items()},
            "basket_amount_gbp": round(sum(by_conf.values()), 2),
            "basket_amount_vs_target": round(sum(by_conf.values()) / target_gbp, 2) if target_gbp else None,
            "primed_for": dict(labels), "flags": dict(flags)}
