"""Hours as part of the resource stack, measured from behaviour.

The only target is the revenue number. A business can also say how many hours a week it will
give (hours_per_week in the target file), and then those hours are a hard limit. If it doesn't,
the engine measures the hours it has actually been giving, from what it did:

  posts it published          HOURS_PER["post"] each
  comments and replies        HOURS_PER["comment"] each
  likes and shares            HOURS_PER["like"] each
  client work                 the hours each active offer takes (from the catalogue)

What it watches, reads or listens to is positioning, not work, so it isn't counted. The
hours per action are settings, stated in the output; they are estimates, not timesheets.
"""
from datetime import timedelta

WINDOW_DAYS = 84
HOURS_PER = {"post": 1.5, "comment": 0.1, "reply": 0.1, "like": 0.02, "share": 0.05, "repost": 0.05}
STRETCH = 1.5   # without a set limit, the brain's actions may ask for up to this much more than you've shown


def observed(data, as_of, committed_hours_per_year):
    start = as_of - timedelta(days=WINDOW_DAYS)
    weeks = WINDOW_DAYS / 7
    counts = {}

    def add(kind):
        counts[kind] = counts.get(kind, 0) + 1

    for p in data.feeds.get("own_posts", []):
        if start <= p["time"] <= as_of:
            add("post")
    for a in data.feeds.get("own_activity", []):
        kind = (a.get("kind") or "").lower()
        kind = {"liked": "like", "shared": "share", "commented": "comment"}.get(kind, kind)
        if kind in HOURS_PER and start <= a["time"] <= as_of:
            add(kind)
    for p in data.feeds.get("audience_posts", []):
        r = (p.get("own_reaction") or "").lower()
        kind = {"liked": "like", "commented": "comment"}.get(r)
        if kind and start <= p["time"] <= as_of:
            add(kind)
    content = sum(HOURS_PER[k] * n for k, n in counts.items()) / weeks
    clients = committed_hours_per_year / 52
    return {
        "per_week": round(content + clients, 1),
        "on_content_and_audience_per_week": round(content, 1),
        "on_clients_per_week": round(clients, 1),
        "from_actions_in_last_weeks": {"weeks": round(weeks), **counts},
        "hours_per_action": HOURS_PER,
    }
