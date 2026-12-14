"""A stand-in brain for the checks: it reads the context and chooses the way a sensible model
might, without calling any real model. It also slips in a few bad choices, which the code must
turn down. Use it only for testing."""
import json


def stand_in(prompt, system=None):
    if system and system.startswith("Say what each piece of text is about"):
        texts = json.loads(prompt[prompt.index("Texts: ") + 7:])
        return json.dumps({"labels": {k: "client relationship" for k in texts}})
    ctx = json.loads(prompt[prompt.index("{"):])
    acts, gaps = [], ctx["gaps"]
    acc = ctx["accounts"]

    def gap(reason):
        return next((g for g in gaps if g["reason"] == reason), None)

    if acc["at_risk"]:
        top = acc["at_risk"][0]
        acts.append({"kind": "fix_the_cause", "accounts": [top["account_id"]], "why": "Largest revenue at risk.",
                     "evidence": [gap("experience falling")["id"], "account:" + top["account_id"]]})
    if acc["renew"]:
        r = acc["renew"][0]
        acts.append({"kind": "keep_value_coming", "accounts": [r["account_id"]], "why": "A pause, not an exit.",
                     "evidence": ["account:" + r["account_id"]]})
    if acc["acquire"]:
        a = acc["acquire"][0]
        acts.append({"kind": "reach_out", "accounts": [a["account_id"]], "why": "Evidence points to an offer.",
                     "evidence": ["account:" + a["account_id"]]})
    w = gap("warm introduction")
    if w:
        acts.append({"kind": "ask_for_introduction", "accounts": [w["accounts"][0]], "why": "A close tie works there.",
                     "evidence": [w["id"]]})
    rising = gap("positioning you can't serve")
    if rising:
        acts.append({"kind": "start_posting", "subject": rising["subjects"][0], "per_month": 2,
                     "why": "The audience is moving there.", "evidence": [rising["id"], "subject:" + rising["subjects"][0]]})
    one = gap("people who engage but never hear back")
    if one:
        acts.append({"kind": "engage_back", "accounts": one["accounts"][:8], "per_month": 16,
                     "why": "They engage; you never reply.", "evidence": [one["id"]]})
    tested = [r for r in ctx["routes"] if r["tested"]]
    if tested:
        best = max(tested, key=lambda r: r["adds_gbp"])
        acts.append({"kind": "pursue_route", "route": best["route"], "why": "The route that adds most.",
                     "evidence": [best["id"]]})
    # bad choices the code must refuse
    acts.append({"kind": "discount_everyone", "why": "x", "evidence": ["gap:1"]})
    acts.append({"kind": "reach_out", "accounts": ["acc_nobody"], "why": "x", "evidence": ["account:acc_nobody"]})
    acts.append({"kind": "post_more", "subject": "AI agents", "per_month": 3, "why": "x", "evidence": ["made:up"]})
    return json.dumps({"actions": acts})


stand_in.label = "stand-in brain"
