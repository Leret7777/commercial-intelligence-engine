"""Turn the action log into signals, and measure relevance between the business and its audience.

Positioning here is read from actions, not from what anyone says about themselves:
  the business's position  what it posts about and what it gives its attention to
  the audience's position   what the people around it post about and engage with
Big actions count more than small ones (SIZE_WEIGHT). Both sides are measured the same way,
so they can be laid side by side.

Relevance is how much the two positions overlap: 1 when the business and its audience spend
their actions on the same things in the same proportions, 0 when they share nothing. It is
measured for every window, so you can watch it move.

Everything here is counting. No model is used, and the same data gives the same signals.
"""
from collections import Counter, defaultdict
from datetime import timedelta

WINDOW_DAYS = 28
NOW_WINDOWS = 3            # "now" is the last 3 windows (12 weeks), "before" the 3 before that
HISTORY_WINDOWS = 6        # relevance is reported for this many windows
SIZE_WEIGHT = {"macro": 3, "micro": 1}   # a setting until the learning record can set it
ENGAGE_KINDS = {"like", "comment", "share", "email_open", "star", "fork", "issue_opened", "repost"}
ONE_WAY_MIN = 3            # engages with you and posts at least this often, and you never react


def _position(actions, start, end, who_self):
    weights = Counter()
    for a in actions:
        if start <= a.time < end and a.about and ((a.who == "self") == who_self):
            weights[a.about] += SIZE_WEIGHT[a.size]
    total = sum(weights.values())
    return {k: v / total for k, v in weights.items()} if total else {}


def _overlap(p, q):
    return round(sum(min(p.get(k, 0), q.get(k, 0)) for k in set(p) | set(q)), 3)


def build(actions, as_of, basket=None):
    w = timedelta(days=WINDOW_DAYS)
    now_start = as_of - NOW_WINDOWS * w
    before_start = now_start - NOW_WINDOWS * w
    end = as_of + timedelta(seconds=1)

    self_now, self_before = _position(actions, now_start, end, True), _position(actions, before_start, now_start, True)
    aud_now, aud_before = _position(actions, now_start, end, False), _position(actions, before_start, now_start, False)

    # what the business published, and how the audience responded to each post
    own_posts = {a.id: a for a in actions if a.who == "self" and a.kind == "post"}
    engaged = defaultdict(set)
    for a in actions:
        if a.who != "self" and a.on in own_posts and a.kind in ENGAGE_KINDS:
            engaged[a.on].add(a.who)
    per_subject, new_per_subject, seen = defaultdict(list), defaultdict(list), set()
    for p in sorted(own_posts.values(), key=lambda p: p.time):
        fresh = engaged[p.id] - seen
        seen |= engaged[p.id]
        if now_start <= p.time < end:
            per_subject[p.about].append(len(engaged[p.id]))
            new_per_subject[p.about].append(len(fresh))
    all_new = [n for v in new_per_subject.values() for n in v]
    avg_all = [n for v in per_subject.values() for n in v]
    avg = sum(avg_all) / len(avg_all) if avg_all else 0

    def count(who_self, kind, about, start, stop, reacting=False):
        return sum(1 for a in actions if start <= a.time < stop and a.about == about and a.kind == kind
                   and (a.who == "self") == who_self and (bool(a.on) == reacting if who_self else True))

    # what the business gives its own attention to (watching, reading, listening, liking, sharing)
    attention = Counter(a.about for a in actions if a.who == "self" and a.kind != "post" and not a.on
                        and a.about and now_start <= a.time < end)
    att_total = sum(attention.values())

    subjects = []
    for about in sorted(set(self_now) | set(self_before) | set(aud_now) | set(aud_before)):
        posts = per_subject.get(about, [])
        per_post = round(sum(posts) / len(posts), 1) if posts else None
        s = {
            "id": f"subject:{about}", "about": about,
            "your_share_now": round(self_now.get(about, 0), 3),
            "your_share_before": round(self_before.get(about, 0), 3),
            "audience_share_now": round(aud_now.get(about, 0), 3),
            "audience_share_before": round(aud_before.get(about, 0), 3),
            "your_attention_share_now": round(attention[about] / att_total, 3) if att_total else 0,
            "your_posts_now": count(True, "post", about, now_start, end),
            "audience_posts_now": count(False, "post", about, now_start, end),
            "your_reactions_to_their_posts_now": sum(
                count(True, k, about, now_start, end, reacting=True) for k in ("like", "comment")),
            "people_engaged_per_post_now": per_post,
            "pull_vs_your_average": round(per_post / avg, 2) if per_post is not None and avg else None,
            "new_people_per_post_now": (round(sum(new_per_subject[about]) / len(new_per_subject[about]), 1)
                                        if new_per_subject.get(about) else None),
        }
        s["gap_now"] = round(s["audience_share_now"] - s["your_share_now"], 3)
        s["audience_moving"] = round(s["audience_share_now"] - s["audience_share_before"], 3)
        subjects.append(s)
    subjects.sort(key=lambda s: -abs(s["gap_now"]))

    history = []
    for i in range(HISTORY_WINDOWS, 0, -1):
        stop = end - (i - 1) * w
        start = stop - w
        history.append({"window_end": (stop - timedelta(seconds=1)).date().isoformat(),
                        "relevance": _overlap(_position(actions, start, stop, True),
                                              _position(actions, start, stop, False))})

    # people who engage with the business and post themselves, but the business never engages back
    engages, posts_by, reacted = Counter(), Counter(), set()
    for a in actions:
        if not (now_start <= a.time < end):
            continue
        if a.who != "self" and a.on in own_posts and a.kind in ENGAGE_KINDS:
            engages[a.who] += 1
        elif a.who != "self" and a.kind == "post":
            posts_by[a.who] += 1
        elif a.who == "self" and a.toward:
            reacted.add(a.toward)
    def company(acc):
        b = basket.get(acc) if basket else None
        c = basket.get(b.account.company_id) if b and b.account.company_id else None
        if not c:
            return {}
        a = c.account
        return {"company": a.name, "industry": a.industry, "funding": a.funding, "hiring": a.hiring,
                "company_stage": c.stage}

    one_way = [{"id": f"one_way:{acc}", "account_id": acc,
                "name": (basket[acc].account.name if basket and acc in basket else "") or acc,
                "engaged_with_your_posts": engages[acc], "their_posts": posts_by[acc], "your_reactions": 0,
                **company(acc)}
               for acc in engages if engages[acc] >= ONE_WAY_MIN and posts_by[acc] >= ONE_WAY_MIN and acc not in reacted]
    # most active posters first: a reply on their posts is seen by their own audience too
    one_way.sort(key=lambda r: (-r["their_posts"], -r["engaged_with_your_posts"]))

    # what one more engaged person is worth a year, on today's conversion
    value = None
    if basket:
        year_ago = as_of - timedelta(days=365)
        people = {a.who for a in actions if a.who != "self" and a.on in own_posts and a.time >= year_ago}
        paid = 0.0
        for p in people:
            b = basket.get(p)
            if not b:
                continue
            paid += b.paid_12m
            company = b.account.company_id
            if company and company in basket:
                paid += basket[company].paid_12m / max(1, sum(1 for x in people if basket.get(x)
                                                             and basket[x].account.company_id == company))
        value = round(paid / len(people), 2) if people else None

    return {
        "as_of": as_of.date().isoformat(), "window_days": WINDOW_DAYS * NOW_WINDOWS,
        "relevance_now": history[-NOW_WINDOWS:] and round(sum(h["relevance"] for h in history[-NOW_WINDOWS:]) / NOW_WINDOWS, 3),
        "relevance_before": round(sum(h["relevance"] for h in history[:-NOW_WINDOWS]) / max(1, HISTORY_WINDOWS - NOW_WINDOWS), 3),
        "relevance_over_time": history,
        "subjects": subjects,
        "one_way": one_way[:20],
        "one_way_total": len(one_way),
        "value_per_engaged_person_gbp": value,
        "new_people_per_post_now_average": round(sum(all_new) / len(all_new), 1) if all_new else None,
        "your_posts_per_month_now": round(len(avg_all) / (NOW_WINDOWS * WINDOW_DAYS / 30.4), 1),
        "unlabelled_actions": sum(1 for a in actions if not a.about and a.text.strip()),
        "settings": {"size_weight": SIZE_WEIGHT, "window_days": WINDOW_DAYS, "one_way_min": ONE_WAY_MIN},
    }
