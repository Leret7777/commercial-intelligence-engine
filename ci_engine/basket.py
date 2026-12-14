"""The basket: every account, its stage, its feeling, and what it has paid.

Stages: not_yet_reached, audience, prospect, customer, former_customer.
The stage comes from behaviour, not from the CRM label; where the two disagree,
the label is reported as stale.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta

STAGE_ORDER = ["not_yet_reached", "audience", "prospect", "customer"]
RECURRING_DAYS = 45      # a monthly payer with no payment for this long has stopped
ONE_OFF_DAYS = 120       # a one-off or per-issue buyer counts as a customer for this long
PAUSE_WINDOW_DAYS = 60   # engagement after cancelling, within this window, means a pause
PAUSE_MIN_EVENTS = 4

POSITIVE = ["brilliant", "useful", "love", "thank", "great", "exactly", "saving", "more of this",
            "applied", "helpful"]
NEGATIVE = ["hype", "not useful", "disagree", "same thing", "sales pitch", "waste", "notice to end"]


@dataclass
class Entry:
    account: object
    stage: str = "not_yet_reached"
    feeling: str = "unknown"
    paid_12m: float = 0.0
    offers: set = field(default_factory=set)
    last_payment: object = None
    last_cancel: object = None
    events: int = 0
    after_cancel: str = ""     # "pause" or "exit" for former customers
    stale_label: bool = False
    notes: list = field(default_factory=list)


def offer_for(event, catalogue):
    """Name the offer behind a payment: from its text if it names one, else by matching the price."""
    text = (event.text or "").lower()
    for key in catalogue:
        if key in text:
            return key
    if event.amount is not None:
        for key, spec in catalogue.items():
            if abs(spec["price_gbp"] - event.amount) < 0.01:
                return key
    return "unknown"


def is_recurring(offer, catalogue):
    return "month" in catalogue.get(offer, {}).get("unit", "")


def build(data, as_of):
    catalogue = data.target["catalogue"]
    by_acc = defaultdict(list)
    for e in data.events:
        by_acc[e.account_id].append(e)
    interested = {r["account_id"] for r in data.record if r.get("outcome") in ("interested", "bought")}

    basket = {}
    for acc_id, acc in data.accounts.items():
        if acc.type == "self":
            continue
        ev = by_acc.get(acc_id, [])
        b = Entry(account=acc, events=len(ev))
        pays = [e for e in ev if e.kind == "payment"]
        cancels = [e for e in ev if e.kind == "cancel"]
        year_ago = as_of - timedelta(days=365)
        for p in pays:
            o = offer_for(p, catalogue)
            b.offers.add(o)
            if p.time >= year_ago and p.amount:
                b.paid_12m += p.amount
        b.last_payment = max((p.time for p in pays), default=None)
        b.last_cancel = max((c.time for c in cancels), default=None)

        # stage from behaviour
        if pays:
            recurring = any(is_recurring(o, catalogue) for o in b.offers)
            window = RECURRING_DAYS if recurring else ONE_OFF_DAYS
            cancelled_after = b.last_cancel and b.last_cancel >= b.last_payment
            if (as_of - b.last_payment).days <= window and not cancelled_after:
                b.stage = "customer"
            else:
                b.stage = "former_customer"
        elif ev:
            researching = acc.type == "agent" and sum(e.kind == "research" for e in ev) >= 3
            asking = any(e.kind in ("conversation", "research") for e in ev) and acc.type == "person"
            b.stage = "prospect" if (researching or asking or acc_id in interested) else "audience"
        else:
            b.stage = "not_yet_reached"

        # pause or exit, for former customers
        if b.stage == "former_customer":
            end = b.last_cancel or b.last_payment
            after = [e for e in ev if e.time > end and e.kind in ("engage", "attention", "conversation")
                     and (e.time - end).days <= PAUSE_WINDOW_DAYS]
            b.after_cancel = "pause" if len(after) >= PAUSE_MIN_EVENTS else "exit"

        # feeling from what they wrote
        texts = " ".join((e.text or "").lower() for e in ev if e.kind in ("engage", "conversation"))
        neg = sum(texts.count(w) for w in NEGATIVE)
        for w in NEGATIVE:          # "not useful" must not also count as "useful"
            texts = texts.replace(w, " ")
        pos = sum(texts.count(w) for w in POSITIVE)
        if pos or neg:
            b.feeling = "positive" if pos > neg * 2 else "negative" if neg > pos else "mixed"

        basket[acc_id] = b

    # links: people and agents count as evidence for their company, and the reverse
    for acc_id, b in basket.items():
        comp = b.account.company_id
        if comp and comp in basket and b.stage in ("audience", "prospect"):
            c = basket[comp]
            if c.stage in ("not_yet_reached", "audience") and \
                    STAGE_ORDER.index(b.stage) > STAGE_ORDER.index(c.stage):
                c.stage = b.stage
                c.notes.append(f"stage from linked {b.account.type} {acc_id}")
    for acc_id, b in basket.items():
        comp = b.account.company_id
        if comp and comp in basket and basket[comp].stage == "customer" and b.events \
                and b.stage in ("audience", "prospect"):
            b.stage = "customer"
            b.notes.append(f"contact at customer company {comp}")

    # stale CRM labels
    for b in basket.values():
        label = (b.account.crm_stage or "").lower()
        if label and label != b.stage:
            b.stale_label = True
    return basket
