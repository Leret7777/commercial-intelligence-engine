"""One run of the whole engine: the code works everything out, the brain decides, the code checks,
and the learning record judges, weighs and records.

  think(data, as_of, ask=..., learn_dir=...)

ask        the plugged-in model (reader.model_from_env), or None. With no model, the run still
           works everything out and returns the brain's context, so someone's own agent can be
           the brain through MCP and hand its choices back (choices=...).
choices    actions chosen outside the engine (by an agent through MCP), checked the same way.
learn_dir  the private folder for the learning record. None keeps it in memory for this run.
"""
from datetime import datetime

from . import accounts as account_reader
from . import actions as action_log
from . import gaps as gap_finder
from . import helm, signals
from .learning import Record
from .reality import run


def think(data, as_of=None, ask=None, learn_dir=None, choices=None, record=True, label_cache=None):
    """record=False reads the learning record but changes nothing in it."""
    as_of = as_of or datetime.now()
    result, basket = run(data, as_of, ask=ask, keep_all=True)
    acts = [a for a in action_log.build(data) if a.time <= as_of]   # nothing from after the date judged
    labelled = action_log.label_missing(acts, ask, cache=label_cache)
    sig = signals.build(acts, as_of, basket)
    readings = account_reader.read(data, basket, result["experience"]["all"], acts, as_of)
    result["experience"].pop("all")
    found = gap_finder.find(result, readings, sig, acts, data, as_of)

    rec = Record(learn_dir, readonly=not record)
    judged = rec.judge(as_of, readings, acts, data, sig["relevance_now"])
    rec.weigh(as_of, data)
    follow = rec.follow_through()
    for s in sig["subjects"]:
        f = follow["by_subject"].get(s["about"])
        if f:
            s["recommended_to_you"], s["you_did_it"], s["you_did_not"] = f["recommended"], f["done"], f["not_done"]
    if follow["not_done"]:
        found.append({"id": f"gap:{len(found) + 1}", "reason": "recommendations you didn't act on",
                      "detail": f"{follow['not_done']} of {follow['judged']} judged recommendations weren't done: "
                                + "; ".join(f"{k.replace('_', ' ')} ({v['not_done']} of {v['recommended']})"
                                            for k, v in follow["by_kind"].items() if v["not_done"]),
                      "accounts": [], "subjects": sorted(follow["by_subject"]), "count": follow["not_done"],
                      "worth_gbp": None,
                      "design_says": "this is part of your own positioning: lean toward what you do, or ask why it isn't happening"})
    learned = rec.learned_for_brain()
    ctx = helm.context(result, readings, found, sig, learned, rec.open_for_brain(as_of))

    brain, problem = None, None
    if choices is not None:
        brain = "your agent"
    elif ask is not None:
        choices, problem = helm.decide(ctx, ask)
        brain = getattr(ask, "label", "model")
    accepted, rejected = helm.check(choices or [], ctx, readings, data.target["catalogue"],
                                    rec.weights, as_of)
    if record and brain:
        rec.record_run(as_of, accepted, sig, brain)

    return {
        "as_of": as_of.date().isoformat(),
        "result": result,
        "accounts_summary": account_reader.summary(readings, data.target["target_gbp"]),
        "gaps": found,
        "relevance": ctx["relevance"],
        "brain": brain,
        "brain_problem": problem,
        "actions": accepted,
        "rejected": rejected,
        "judged_this_run": judged,
        "learned": learned,
        "labelling": labelled,
        "settings": helm.settings(),
        "_context": ctx,
        "_readings": readings,
    }


def brain_actions_text(out, gbp):
    """The brain's actions as plain lines for the message."""
    lines = []
    if out["brain"] is None:
        lines.append("No actions yet: no brain is plugged in, so nothing has been decided. Plug in a model "
                     "(CI_MODEL), or let your own agent decide through the MCP server. What it will decide from:")
        for g in out["gaps"][:5]:
            lines.append(f"- {g['reason'].capitalize()}: {g['detail']} ({g['design_says']}).")
        return lines
    if out["brain_problem"]:
        lines.append(f"Nothing was recommended this run: {out['brain_problem']}.")
    if out["actions"]:
        lines.append(f"Do next (decided by {out['brain']}, checked and priced by the code):")
        for i, a in enumerate(out["actions"], 1):
            what = a["kind"].replace("_", " ")
            on = a["subject"] or a["route"] or ""
            if a["accounts"]:
                names = [out["_readings"][x]["name"] for x in a["accounts"][:3]]
                on = ", ".join(names) + (f" and {len(a['accounts']) - 3} more" if len(a["accounts"]) > 3 else "")
            worth = (f"worth about {gbp(a['value_gbp_a_year'])} a year" if a["value_gbp_a_year"] > 0 else
                     f"frees {abs(a['hours_a_year']):.0f} hours" if a["hours_a_year"] < 0 else
                     f"{gbp(a['at_stake_gbp'])} at stake" if a["at_stake_gbp"] else "no money counted yet")
            head = f"{what.capitalize()}: {on}." if on else f"{what.capitalize()}."
            lines.append(f"{i}. {head} {a['why']} ({worth}; {a['hours_a_year']:.0f} hours a year)")
    if out["rejected"]:
        lines.append(f"The code turned down {len(out['rejected'])} of the brain's choices; they are in the JSON with the reasons.")
    if out["judged_this_run"]:
        worked = sum(1 for j in out["judged_this_run"] if j["worked"])
        lines.append(f"Results came in for {len(out['judged_this_run'])} earlier recommendations: {worked} worked.")
    return lines
