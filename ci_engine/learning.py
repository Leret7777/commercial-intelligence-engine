"""The learning record: what the brain recommended, what happened, and the weights that come out of it.

Every run:
  1. judge   recommendations whose check date has passed: was it done, and did it work?
             Judged from the data where the data can show it; anyone can also say what happened.
  2. weigh   for each kind of action: how often it gets done, how often it works, and how the
             result compared with what the code expected. These are the learned weights. They
             start from settings (and from the business's own record of outreach, where it has
             one: a "no" is evidence) and keep shifting as results come in. Every change is kept
             as a new version.
  3. record  the new recommendations, with the baseline they will be judged against, and a
             snapshot of relevance between the business and its audience, so relevance can be
             followed run by run and set against what was done.

Files (in the learning folder, private, never in the repo):
  recommendations.jsonl  judgements.jsonl  relevance.jsonl  weights.json
"""
import json
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from statistics import median

from .signals import ENGAGE_KINDS

PRIOR_STRENGTH = 2   # the starting chance counts as this many past results until real ones come in
# Starting chance that each kind of action works, before any results. Settings, stated in every answer.
START_CHANCE = {
    "fix_the_cause": 0.5, "keep_value_coming": 0.6, "offer_more": 0.3, "offer_another_product": 0.2,
    "reach_out": 0.1, "ask_for_introduction": 0.15, "get_information": 0.8, "find_out_why": 0.6,
    "engage_back": 0.05, "post_more": 0.5, "start_posting": 0.3, "post_less": 0.7,
    "join_the_conversation": 0.3, "build_offer": 0.02, "pursue_route": 0.5, "test_route": 0.3,
    "fix_the_data": 0.8,
}


def _read_jsonl(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _append(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as f:
        for r in rows:
            f.write(json.dumps(r, default=str) + "\n")


class Record:
    """folder=None keeps everything in memory for this run only. readonly=True reads the folder
    but writes nothing (for questions that shouldn't change the record)."""

    def __init__(self, folder=None, readonly=False):
        self.dir = Path(folder) if folder else None
        self.readonly = readonly
        self.recs = _read_jsonl(self.dir / "recommendations.jsonl") if self.dir else []
        self.judged = _read_jsonl(self.dir / "judgements.jsonl") if self.dir else []
        self.relevance = _read_jsonl(self.dir / "relevance.jsonl") if self.dir else []
        wpath = self.dir / "weights.json" if self.dir else None
        self.weights = json.loads(wpath.read_text()) if wpath and wpath.exists() else {"version": 0, "history": []}

    def _write(self, name, rows):
        if self.dir and not self.readonly:
            _append(self.dir / name, rows)

    # ---------- what is still open
    def open(self, as_of):
        done = {j["rec_id"] for j in self.judged if j.get("final", True)}
        return [r for r in self.recs if r["id"] not in done]

    def open_for_brain(self, as_of):
        return [{"kind": r["kind"], "subject": r.get("subject"), "accounts": r.get("accounts"),
                 "recommended_on": r["as_of"], "check_after": r["check_after"], "why": r["why"]}
                for r in self.open(as_of)]

    # ---------- 1. judge
    def judge(self, as_of, readings, actions, data, relevance_now=None):
        new = []
        for r in self.open(as_of):
            if datetime.fromisoformat(r["check_after"]) > as_of:
                continue
            start, end = datetime.fromisoformat(r["as_of"]), datetime.fromisoformat(r["check_after"])
            done, success, ratio, note = _judge_one(r, start, end, readings, actions, data)
            before = r.get("relevance_then")
            after = relevance_now
            new.append({"rec_id": r["id"], "kind": r["kind"], "judged_on": as_of.date().isoformat(),
                        "done": done, "worked": success, "result_vs_expected": ratio, "note": note,
                        "relevance_then": before, "relevance_now": after, "source": "data", "final": True})
        if new:
            self._write("judgements.jsonl", new)
            self.judged += new
        return new

    def told(self, rec_id, done, worked, note=""):
        """Someone says what happened: for what the data can't show (a call, a meeting, a no)."""
        rec = next((r for r in self.recs if r["id"] == rec_id), None)
        if not rec:
            raise ValueError(f"no recommendation {rec_id}")
        row = {"rec_id": rec_id, "kind": rec["kind"], "judged_on": datetime.now().date().isoformat(),
               "done": bool(done), "worked": None if worked is None else bool(worked), "result_vs_expected": None,
               "note": note[:500], "source": "told", "final": True}
        self._write("judgements.jsonl", [row])
        self.judged.append(row)
        return row

    # ---------- 2. weigh
    def weigh(self, as_of, data=None):
        stats = defaultdict(lambda: {"done": 0, "known": 0, "worked": 0, "judged": 0, "ratios": []})
        for j in self.judged:
            s = stats[j["kind"]]
            if j["done"] is not None:
                s["known"] += 1
                s["done"] += int(j["done"])
            if j["worked"] is not None:
                s["judged"] += 1
                s["worked"] += int(j["worked"])
            if j.get("result_vs_expected") is not None:
                s["ratios"].append(j["result_vs_expected"])
        # the business's own record of outreach, before any recommendation of ours: a "no" is evidence
        seeded = {}
        if data is not None and data.record:
            outs = [(r.get("outcome") or "").lower() for r in data.record if (r.get("action") or "") == "outreach"]
            outs = [o for o in outs if o]
            if outs:
                seeded = {"n": len(outs), "bought": outs.count("bought"), "interested": outs.count("interested")}
        by_kind = {}
        for kind, start in START_CHANCE.items():
            s = stats.get(kind, {"done": 0, "known": 0, "worked": 0, "judged": 0, "ratios": []})
            a, n, source = start * PRIOR_STRENGTH, PRIOR_STRENGTH, "setting"
            if kind == "reach_out" and seeded:
                a, n = seeded["bought"] + 0.5 * seeded["interested"], seeded["n"]
                source = f"your record: {seeded['bought']} bought and {seeded['interested']} interested from {seeded['n']} outreach"
            if s["judged"]:
                source = (source + " + " if source != "setting" else "") + f"{s['judged']} judged recommendations"
            chance = (a + s["worked"]) / (n + s["judged"])
            ratios = s["ratios"]
            cal = max(0.2, min(2.0, median(ratios))) if len(ratios) >= 2 else 1.0
            by_kind[kind] = {"chance_it_works": round(chance, 3), "followed_rate": round(s["done"] / s["known"], 2)
                             if s["known"] else None, "judged": s["judged"], "calibration": round(cal, 2),
                             "from": source}
        if by_kind != {k: v for k, v in self.weights.get("by_kind", {}).items()}:
            version = self.weights.get("version", 0) + 1
            history = self.weights.get("history", [])[-50:]
            if self.weights.get("by_kind"):
                history.append({"version": self.weights["version"], "as_of": self.weights["as_of"],
                                "by_kind": self.weights["by_kind"]})
            self.weights = {"version": version, "as_of": as_of.date().isoformat(), "by_kind": by_kind,
                            "history": history}
            if self.dir and not self.readonly:
                self.dir.mkdir(parents=True, exist_ok=True)
                (self.dir / "weights.json").write_text(json.dumps(self.weights, indent=1))
        return self.weights

    def follow_through(self):
        """What the business did with what it was told: by kind of action and by subject.
        Not doing something is a choice, and it is read as part of the business's own positioning."""
        recs = {r["id"]: r for r in self.recs}
        by_kind, by_subject = {}, {}
        judged = not_done = 0
        for j in self.judged:
            r = recs.get(j["rec_id"])
            if not r or j["done"] is None:
                continue
            judged += 1
            not_done += int(not j["done"])
            for key, table in ((r["kind"], by_kind), (r.get("subject"), by_subject)):
                if key:
                    row = table.setdefault(key, {"recommended": 0, "done": 0, "not_done": 0})
                    row["recommended"] += 1
                    row["done" if j["done"] else "not_done"] += 1
        return {"judged": judged, "not_done": not_done, "by_kind": by_kind, "by_subject": by_subject}

    def learned_for_brain(self):
        w = self.weights
        recent = [{k: j[k] for k in ("kind", "judged_on", "done", "worked", "result_vs_expected", "note")}
                  for j in self.judged[-15:]]
        return {"version": w.get("version"), "by_kind": w.get("by_kind", {}), "recent_results": recent}

    # ---------- 3. record
    def record_run(self, as_of, accepted, sig, brain_label):
        snap = {"as_of": as_of.date().isoformat(), "relevance_now": sig["relevance_now"],
                "relevance_over_time": sig["relevance_over_time"],
                "gaps_by_subject": {s["about"]: s["gap_now"] for s in sig["subjects"]}}
        self._write("relevance.jsonl", [snap])
        self.relevance.append(snap)
        rows = []
        for i, a in enumerate(accepted):
            rid = f"rec_{as_of.date().isoformat()}_{len(self.recs) + i + 1:04d}"
            a["id"] = rid
            rows.append({"id": rid, "as_of": as_of.isoformat(), "check_after": a["check_after"], "kind": a["kind"],
                         "subject": a.get("subject"), "accounts": a.get("accounts"), "offer": a.get("offer"),
                         "route": a.get("route"),
                         "per_month": a["per_month"], "why": a["why"], "evidence": a["evidence"],
                         "expected": a["expected"], "value_gbp_a_year": a["value_gbp_a_year"],
                         "hours_a_year": a["hours_a_year"], "brain": brain_label,
                         "relevance_then": sig["relevance_now"]})
        self._write("recommendations.jsonl", rows)
        self.recs += rows
        return rows


# ---------- how each kind of action is judged from the data

def new_people_per_post(actions, subject, start, end):
    own = sorted([a for a in actions if a.who == "self" and a.kind == "post"], key=lambda a: a.time)
    engaged = defaultdict(set)
    for a in actions:
        if a.who != "self" and a.kind in ENGAGE_KINDS and a.on:
            engaged[a.on].add(a.who)
    seen, counts = set(), []
    for p in own:
        fresh = engaged[p.id] - seen
        seen |= engaged[p.id]
        if start <= p.time < end and (subject is None or p.about == subject):
            counts.append(len(fresh))
    return (sum(counts) / len(counts) if counts else None), len(counts)


def _judge_one(r, start, end, readings, actions, data):
    kind, subject, accounts = r["kind"], r.get("subject"), r.get("accounts") or []
    months = max(0.5, (end - start).days / 30.4)
    exp = r.get("expected") or {}
    window = [a for a in actions if start <= a.time < end]

    if kind in ("post_more", "start_posting", "post_less"):
        mine = [a for a in window if a.who == "self" and a.kind == "post" and a.about == subject]
        base = exp.get("baseline_posts_per_month", 0)
        if kind == "post_more":
            done = len(mine) >= (base + 0.5 * r["per_month"]) * months
        elif kind == "start_posting":
            done = len(mine) >= 1
        else:
            done = len(mine) <= max(0, base - 0.5 * r["per_month"]) * months
        if kind == "post_less":
            after, _ = new_people_per_post(actions, None, start, end)
            before, _ = new_people_per_post(actions, None, start - (end - start), start)
            ratio = round(after / before, 2) if after is not None and before else None
            return done, (ratio >= 0.9 if ratio is not None else None), ratio, "reach held up" if ratio and ratio >= 0.9 else ""
        got, n = new_people_per_post(actions, subject, start, end)
        want = exp.get("expected") or 0
        ratio = round(got / want, 2) if got is not None and want else None
        return done, (ratio >= 0.8 if ratio is not None else None), ratio, f"{n} posts on it in the period"

    if kind == "join_the_conversation":
        mine = [a for a in window if a.who == "self" and a.on and a.about == subject]
        done = len(mine) >= 0.5 * r["per_month"] * months
        posters = {a.who for a in actions if a.who != "self" and a.kind == "post" and a.about == subject}
        own = {a.id for a in actions if a.who == "self" and a.kind == "post"}
        after = {a.who for a in window if a.who in posters and a.on in own}
        before = {a.who for a in actions if start - (end - start) <= a.time < start and a.who in posters and a.on in own}
        ratio = round(len(after) / len(before), 2) if before else None
        return done, (len(after) > len(before)) if done else None, ratio, f"{len(after)} of those posters engaged with you"

    if kind == "engage_back":
        reacted = {a.toward for a in window if a.who == "self" and a.toward}
        done = len(reacted & set(accounts)) >= len(accounts) / 2
        base = exp.get("baseline") or {}
        after = sum(1 for a in window if a.who in accounts and a.on) / months
        before = sum(base.values()) or None
        talked = any(a.who in accounts and a.kind == "conversation" for a in window)
        ratio = round(after / before, 2) if before else None
        return done, (talked or (ratio is not None and ratio > 1.1)) if done else None, ratio, \
            "a conversation started" if talked else ""

    if kind == "pursue_route":
        from .basket import offer_for
        cat = data.target["catalogue"]
        route = r.get("route") or r.get("offer")
        sold = sum(1 for e in data.events if e.kind == "payment" and start <= e.time < end and offer_for(e, cat) == route)
        before = sum(1 for e in data.events if e.kind == "payment" and start - (end - start) <= e.time < start
                     and offer_for(e, cat) == route)
        planned = (exp.get("planned_extra_a_year") or 0) * months / 12
        ratio = round((sold - before) / planned, 2) if planned else None
        return None, (ratio >= 0.5) if ratio is not None else None, ratio, f"{sold} sold in the period against {before} before"

    if kind == "build_offer":
        served = {s for h in data.target.get("offer_hints", {}).values() for s in h.get("subjects", [])}
        done = subject in served
        return done, None, None, "an offer now covers it" if done else "no offer covers it yet"

    if kind == "test_route":   # one small sale of an untested route: did it sell?
        from .basket import offer_for
        cat = data.target["catalogue"]
        sold = sum(1 for e in data.events if e.kind == "payment" and start <= e.time < end
                   and offer_for(e, cat) == r.get("route"))
        return (sold > 0) or None, sold > 0, None, f"{sold} sold in the period" if sold else "no sale yet"

    if kind == "fix_the_data":   # judged by whether the missing data the gap named is still missing
        still = []
        if data.target.get("catalogue_note"):
            still.append("prices are still placeholders")
        if not any("cost_gbp_per_unit" in v for v in data.target["catalogue"].values()):
            still.append("no delivery costs in money")
        done = not still
        return done, done, None, "; ".join(still) if still else "the missing data is in"

    # actions on accounts: judged by what changed in each account
    base = exp.get("accounts") or {}
    outcomes = []
    for acc in accounts:
        now, then = readings.get(acc), base.get(acc, {})
        if not now:
            continue
        talked = any(a.who == acc and a.kind == "conversation" for a in window)
        logged = any(x.get("account_id") == acc and x.get("date") and start.date().isoformat() <= x["date"] < end.date().isoformat()
                     for x in data.record)
        if kind == "fix_the_cause":
            ok = now["stage"] == "customer" and (now.get("experience") or {}).get("status") not in ("slow slide", "sudden break")
        elif kind == "keep_value_coming":
            ok = now["stage"] == "customer"
        elif kind in ("offer_more", "offer_another_product"):
            ok = now["amount_gbp"] > then.get("amount_gbp", 0) * 1.05
        elif kind == "reach_out":
            order = ["not_yet_reached", "audience", "prospect", "customer"]
            ok = now["stage"] in order and then.get("stage") in order and order.index(now["stage"]) > order.index(then["stage"])
        elif kind == "ask_for_introduction":
            ok = now["stage"] != "not_yet_reached"
        elif kind == "get_information":
            ok = not any(f["flag"] == "not enough known" for f in now["flags"])
        elif kind == "find_out_why":
            ok = talked or not any(f["flag"] == "evidence disagrees" for f in now["flags"])
        else:
            ok = None
        outcomes.append((ok, talked or logged))
    if not outcomes:
        return None, None, None, "accounts no longer in the data"
    worked = [o for o, _ in outcomes if o is not None]
    done = any(d for _, d in outcomes) or None
    return done, (sum(worked) >= len(worked) / 2) if worked else None, None, \
        f"{sum(1 for o in worked if o)} of {len(worked)} accounts moved the right way"
