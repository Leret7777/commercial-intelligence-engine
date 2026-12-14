"""Ask why: every gap between the basket and the target sits in a specific place and has a reason.

Each finding names its reason, the accounts or subjects involved, what is at stake, and what
the design says to do about it. The brain decides which ones to act on; this module only finds
them, the same way every run.

Reasons, from the design:
  not enough known · hasn't moved in months · experience falling · too few in the basket ·
  demand ahead of delivery · the business's own data missing · evidence disagrees
Patterns and positioning, also from the design:
  a pattern across the basket · positioning the business can't serve · the business and its
  audience heading different ways · a subject the audience reacts to but doesn't position on ·
  people who engage but never hear back · warm introductions
"""
from collections import defaultdict
from datetime import timedelta

STILL_DAYS = 60          # an account with no actions for this long, after being active, "hasn't moved"
PATTERN_MIN_PEOPLE = 20  # people at companies engaging the same subject, newly, to count as a pattern
PATTERN_RISE = 2.0       # ... at least this many times more than the 90 days before
MOVING = 0.05            # the audience's share of a subject rising by this much counts as moving toward it
LOW_ATTENTION = 0.10
HIGH_ATTENTION = 0.35


def _ids(rows, n=20):
    return [r["account_id"] for r in rows][:n]


def find(result, readings, sig, actions, data, as_of):
    out = []

    def add(reason, detail, design_says, accounts=None, subjects=None, worth=None, count=None):
        out.append({"id": f"gap:{len(out) + 1}", "reason": reason, "detail": detail,
                    "accounts": accounts or [], "subjects": subjects or [], "count": count,
                    "worth_gbp": round(worth, 2) if worth is not None else None, "design_says": design_says})

    rs = list(readings.values())

    # not enough known
    unknown = sorted([r for r in rs if any(f["flag"] == "not enough known" for f in r["flags"])],
                     key=lambda r: -r["positioning"]["actions_read"])
    if unknown:
        add("not enough known", f"{len(unknown)} companies are engaging but their industry, size or funding is missing",
            "go and get the information", _ids(unknown), count=len(unknown),
            worth=sum(r["amount_gbp"] for r in unknown))

    # hasn't moved in months
    last_seen = {}
    for a in actions:
        if a.who != "self":
            last_seen[a.who] = a.time
    still = sorted([r for r in rs if r["stage"] in ("prospect",) or "acquire" in r["primed_for"]
                    if r["account_id"] in last_seen and (as_of - last_seen[r["account_id"]]).days >= STILL_DAYS
                    and r["amount_gbp"] > 0], key=lambda r: -r["amount_gbp"])
    if still:
        add("hasn't moved in months", f"{len(still)} prospects or accounts worth acquiring have done nothing for "
            f"{STILL_DAYS}+ days", "find out why before pushing harder", _ids(still), count=len(still),
            worth=sum(r["amount_gbp"] for r in still))

    # experience falling
    risk = sorted([r for r in rs if r["experience"] and r["experience"]["status"] in ("slow slide", "sudden break")],
                  key=lambda r: -(r["experience"]["revenue_at_risk_gbp"] or 0))
    if risk:
        add("experience falling", "; ".join(f"{r['name']}: {r['experience']['status']}, {r['experience']['cause']}"
                                            for r in risk[:5]),
            "fix the cause it names, if the fix is worth its cost", _ids(risk), count=len(risk),
            worth=sum(r["experience"]["revenue_at_risk_gbp"] or 0 for r in risk))

    # evidence disagrees
    conflict = [r for r in rs if any(f["flag"] == "evidence disagrees" for f in r["flags"])]
    for r in conflict:
        f = next(f for f in r["flags"] if f["flag"] == "evidence disagrees")
        add("evidence disagrees", f"{r['name']}: {f['detail']}", "ask why before the next renewal",
            [r["account_id"]], worth=r["amount_gbp"])

    # too few in the basket
    bs = result["basket"]
    now, needed = bs.get("revenue_per_reached_account_now"), bs.get("revenue_per_reached_account_needed")
    if now and needed and needed > now * 1.25:
        reach = sorted([r for r in rs if r["stage"] == "not_yet_reached" and "acquire" in r["primed_for"]],
                       key=lambda r: -r["amount_gbp"])
        add("too few in the basket", f"the target needs £{needed:,.0f} from each account reached; today it is "
            f"£{now:,.0f}. {len(reach)} accounts not yet reached look like your paying ones",
            "bring more in, and say from where", _ids(reach), count=len(reach),
            worth=sum(r["amount_gbp"] for r in reach))

    # demand ahead of delivery (for a creator, delivery is hours)
    plan, seen = result["plan"], result["standing"]["hours_you_have_been_giving"]
    if plan["hours_left_after_mix"] is not None:
        if plan["hours_left_after_mix"] <= 0 and plan.get("left_after_mix", 0) > 0:
            add("demand ahead of delivery", "the routes that would close the gap need more hours than are left",
                "use the options in the resources: price, delegation, products that take no hours", worth=plan["left_after_mix"])
    else:
        need = (result["standing"]["committed_hours_per_year"] + plan["mix_hours_per_year"]) / 52 + seen["on_content_and_audience_per_week"]
        if need > seen["per_week"] * 1.25:
            add("demand ahead of delivery", f"the plan needs about {need:.0f} hours a week; from what you did in the last "
                f"12 weeks, you've been giving about {seen['per_week']:.0f}",
                "find the hours, raise prices, or choose routes that take fewer hours", worth=plan["gap"])

    # the business's own data missing
    missing = []
    if not any(r["experience"] and "delivery_and_service" in str(r["experience"]) for r in rs):
        missing.append("delivery and support records (late orders, tickets), so experience can use them")
    if data.target.get("catalogue_note"):
        missing.append("real prices for the routes: " + data.target["catalogue_note"])
    if not any("cost_gbp_per_unit" in v for v in data.target["catalogue"].values()):
        missing.append("what each offer costs to deliver in money, beside the hours")
    if sig.get("unlabelled_actions"):
        missing.append(f"{sig['unlabelled_actions']} actions with text no one has read yet (needs a model)")
    if missing:
        add("the business's own data is missing", "; ".join(missing), "flag it and ask for it", count=len(missing))

    # a pattern across the basket: a group of people at companies that has turned toward one subject.
    # Two ways to show it: many more of them post or write about it than before; or many new people
    # arrive whose actions are mostly about that one subject (counting reactions to your posts, which
    # is fair because each of them chose that subject over the others you post about).
    cut, prev = as_of - timedelta(days=90), as_of - timedelta(days=180)
    own_posts = {a.id for a in actions if a.who == "self" and a.kind == "post"}
    starts = {"now": defaultdict(set), "before": defaultdict(set)}
    seen_before, now_actions = set(), defaultdict(list)
    for a in actions:
        if a.who == "self" or not a.about or a.time < prev:
            continue
        r = readings.get(a.who)
        if not r or r["type"] != "person" or not r["company_id"]:
            continue
        if a.time >= cut:
            now_actions[a.who].append(a.about)
            if a.on not in own_posts:
                starts["now"][a.about].add(a.who)
        else:
            seen_before.add(a.who)
            if a.on not in own_posts:
                starts["before"][a.about].add(a.who)
    focused = defaultdict(set)
    for who, abouts in now_actions.items():
        if who in seen_before or len(abouts) < 3:
            continue
        top, n = max(((k, abouts.count(k)) for k in set(abouts)), key=lambda kv: kv[1])
        if n / len(abouts) >= 0.5:
            focused[top].add(who)
    for about in set(starts["now"]) | set(focused):
        n_now, n_before = len(starts["now"][about]), len(starts["before"][about])
        rising = n_now >= PATTERN_MIN_PEOPLE and n_now >= PATTERN_RISE * max(1, n_before)
        group = starts["now"][about] if rising else focused[about]
        if not (rising or len(focused[about]) >= PATTERN_MIN_PEOPLE):
            continue
        industries = defaultdict(int)
        for p in group:
            industries[data.accounts[readings[p]["company_id"]].industry or "unknown"] += 1
        top = ", ".join(f"{k} ({v})" for k, v in sorted(industries.items(), key=lambda kv: -kv[1])[:3])
        how = (f"{n_now} people at companies posted or wrote about it in the last 90 days, against {n_before} before"
               if rising else f"{len(group)} new people at companies arrived in the last 90 days, mostly engaging with it")
        add("a pattern across the basket", f"{how}. Industries: {top}",
            "build an offer or a partnership around it", sorted(group)[:20], [about], count=len(group))

    # positioning the business can't serve
    served = {s for h in data.target.get("offer_hints", {}).values() for s in h.get("subjects", [])}
    for s in sig["subjects"]:
        if s["audience_moving"] >= MOVING and s["about"] not in served and s["your_posts_now"] == 0:
            add("positioning you can't serve", f"your audience is moving toward {s['about']} "
                f"({s['audience_share_before']:.0%} to {s['audience_share_now']:.0%} of their actions); no offer "
                "covers it and you don't post about it", "keep it: if it keeps growing, it is what to build next",
                subjects=[s["about"]])

    # heading different ways: high audience share where your own attention is low, and the reverse
    yours = [s for s in sig["subjects"] if s["your_attention_share_now"] >= HIGH_ATTENTION]
    yours_text = ", ".join(f"{y['about']} ({y['your_attention_share_now']:.0%})" for y in yours)
    for s in sig["subjects"]:
        if s["audience_share_now"] >= 0.1 and s["your_attention_share_now"] < LOW_ATTENTION and yours:
            add("you and your audience are heading different ways",
                f"{s['about']} is {s['audience_share_now']:.0%} of your audience's actions but "
                f"{s['your_attention_share_now']:.0%} of your own attention, while most of your attention goes to {yours_text}",
                "change what you offer or give attention to, or decide that audience is not the target",
                subjects=[s["about"]] + [y["about"] for y in yours])

    # the audience reacts to it but doesn't position on it
    for s in sig["subjects"]:
        if s["your_posts_now"] and not s["audience_posts_now"] and (s["pull_vs_your_average"] or 0) >= 0.8:
            add("reaction without positioning", f"people engage with your posts on {s['about']}, but none of them "
                "post about it themselves", "keep it as content; don't build an offer on it", subjects=[s["about"]])

    # people who engage with you but never hear back
    if sig["one_way"]:
        add("people who engage but never hear back", f"{sig['one_way_total']} people engage with your posts and post "
            f"themselves, and you haven't reacted to any of them; the most active: "
            f"{', '.join(o['name'] for o in sig['one_way'][:5])}", "engage back, starting with the most active",
            _ids(sig["one_way"]), count=sig["one_way_total"])

    # warm introductions
    warm = [r for r in rs if r.get("introduced_by") and "acquire" in r["primed_for"]]
    for r in sorted(warm, key=lambda r: -r["amount_gbp"])[:5]:
        friend = readings[r["introduced_by"]]
        add("warm introduction", f"{friend['name']} is close to you and is at {r['name']}, which you haven't reached",
            "ask for the introduction", [r["account_id"], friend["account_id"]], worth=r["amount_gbp"])
    return out
