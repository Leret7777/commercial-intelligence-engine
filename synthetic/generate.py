#!/usr/bin/env python3
"""Synthetic data for the commercial intelligence engine.

The business: a creator who publishes on LinkedIn, Substack and GitHub, and
earns from paid subscriptions, consulting, templates and sponsorships.

data/   what the engine is allowed to read (messy on purpose)
truth/  what the engine should find (never read by the engine)

Run:  python3 generate.py
Only the Python standard library is used. The same seed gives the same data.
"""
import csv
import json
import random
from datetime import date, datetime, timedelta
from pathlib import Path

SEED = 7
START = date(2026, 1, 1)
END = date(2026, 12, 8)
HERE = Path(__file__).parent
DATA = HERE / "data"
TRUTH = HERE / "truth"
rng = random.Random(SEED)

# Offers sold in 2026 (used for the events and the record).
OFFERS = {
    "paid_subscription": {"price_gbp": 8, "per": "month"},
    "consulting_retainer": {"price_gbp": 2750, "per": "month"},
    "template_pack": {"price_gbp": 100, "per": "one-off"},
    "newsletter_sponsorship": {"price_gbp": 1500, "per": "issue"},
}

# The open catalogue of revenue routes the engine can mix to reach the target.
# Prices are placeholders: replace them with market data before trusting a result.
CATALOGUE = {
    "paid_subscription":      {"unit": "subscriber per month", "price_gbp": 8,     "hours_per_unit": 0},
    "newsletter_sponsorship": {"unit": "issue",                "price_gbp": 1500,  "hours_per_unit": 1},
    "brand_partnership":      {"unit": "campaign",             "price_gbp": 3000,  "hours_per_unit": 10},
    "ugc_video":              {"unit": "video",                "price_gbp": 500,   "hours_per_unit": 4},
    "affiliate":              {"unit": "referred sale",        "price_gbp": 20,    "hours_per_unit": 0},
    "template_pack":          {"unit": "sale",                 "price_gbp": 100,   "hours_per_unit": 0},
    "speaking_event":         {"unit": "event",                "price_gbp": 1500,  "hours_per_unit": 8},
    "modelling_booking":      {"unit": "day",                  "price_gbp": 800,   "hours_per_unit": 8},
    "collaboration":          {"unit": "joint project",        "price_gbp": 2000,  "hours_per_unit": 15},
    "advising":               {"unit": "client per month",     "price_gbp": 1000,  "hours_per_unit": 4},
    "consulting_retainer":    {"unit": "client per month",     "price_gbp": 2750,  "hours_per_unit": 16},
    "freelance_project":      {"unit": "project",              "price_gbp": 5000,  "hours_per_unit": 40},
    "build_tool_for_company": {"unit": "project",              "price_gbp": 12000, "hours_per_unit": 80},
}

# What each offer is for, so the engine can match an account's positioning and words to an offer.
# The business writes these; they are its own description of what it sells.
OFFER_HINTS = {
    "paid_subscription": {"subjects": ["AI agents", "sales automation", "commercial intelligence",
                                       "deep tech commercialisation", "privacy as a moat", "satcoms vs telecoms"],
                          "words": ["subscribe", "paid tier"]},
    "consulting_retainer": {"subjects": ["deep tech commercialisation", "commercial intelligence"],
                            "words": ["consulting", "set this up", "proposal", "retainer", "work with you"]},
    "advising": {"subjects": ["deep tech commercialisation", "commercial intelligence"], "words": ["advise", "advisor"]},
    "build_tool_for_company": {"subjects": ["AI agents", "sales automation"], "words": ["build us", "tool for"],
                               "research": True},
    "template_pack": {"subjects": ["sales automation"], "words": ["template"]},
    "newsletter_sponsorship": {"subjects": [], "words": ["sponsor"]},
    "brand_partnership": {"subjects": [], "words": ["partnership", "partner with"]},
    "speaking_event": {"subjects": [], "words": ["speak at", "panel", "keynote"]},
    "modelling_booking": {"subjects": [], "words": ["shoot", "booking", "model for"]},
}

TARGET = {
    "target_gbp": 100000,
    "period": "2027",
    "hours_per_week": 10,
    "max_consulting_clients": 3,
    "catalogue_note": "Prices are placeholders; replace with market data.",
    "catalogue": CATALOGUE,
    "offer_hints": OFFER_HINTS,
}

FIRST = ["Ada", "Ben", "Chika", "Dev", "Ella", "Femi", "Grace", "Hugo", "Ifeoma", "Jon",
         "Kemi", "Liam", "Maya", "Noah", "Olu", "Priya", "Quinn", "Rosa", "Sam", "Tara",
         "Uche", "Vik", "Wen", "Xin", "Yara", "Zane", "Amara", "Bola", "Chen", "Dami"]
LAST = ["Adeyemi", "Brown", "Chukwu", "Davies", "Evans", "Fofana", "Green", "Hughes",
        "Ibe", "Jones", "Khan", "Lee", "Mensah", "Nwosu", "Okafor", "Patel", "Quayle",
        "Reid", "Singh", "Taylor", "Usman", "Vance", "Walsh", "Xu", "Young", "Zhou"]
CITIES = ["Manchester", "London", "Lagos", "Berlin", "New York", "Singapore", "Bristol", ""]
INDUSTRIES = ["semiconductors", "satellite communications", "quantum computing",
              "advanced materials", "energy storage", "robotics", "fintech",
              "marketing agency", "B2B software"]
DEEP_TECH = INDUSTRIES[:6]
TOPICS = ["commercial intelligence", "deep tech commercialisation", "AI agents",
          "sales automation", "privacy as a moat", "satcoms vs telecoms"]

POS = ["This is exactly what we're seeing.", "Brilliant breakdown, thank you.",
       "Saving this for my team.", "More of this please!", "Really useful, applied it today."]
NEU = ["Interesting.", "Thanks for sharing.", "Noted.", "Fair point.", "Makes sense."]
NEG = ["This is all hype.", "Not useful anymore.", "You keep saying the same thing.",
       "Disagree completely.", "Another sales pitch."]

accounts, events, record, posts, truth_accounts, cases = [], [], [], [], [], []
_ids = {"acc": 0, "evt": 0, "act": 0}


def new_id(kind):
    _ids[kind] += 1
    return f"{kind}_{_ids[kind]:05d}"


def ts(d, hour=None):
    h = hour if hour is not None else rng.randint(7, 22)
    return datetime(d.year, d.month, d.day, h, rng.randint(0, 59))


def messy_amount(gbp):
    """Payments arrive in mixed formats, as real exports do."""
    r = rng.random()
    if r < 0.01:
        return "", ""
    if r < 0.25:
        return f"£{gbp:.2f}", "GBP"
    if r < 0.40:
        return f"{gbp}", "gbp"
    return f"{gbp:.2f}", "GBP"


def add_event(acc, d, source, etype, post_id="", amount=None, text="", reply_hours=""):
    occurred = ts(d)
    lag = 0 if rng.random() > 0.08 else rng.randint(1, 21)   # late updates
    ingested = occurred + timedelta(days=lag, minutes=rng.randint(0, 90))
    amt, cur = ("", "")
    if amount is not None:
        amt, cur = messy_amount(amount)
    occurred_s = "" if rng.random() < 0.004 else occurred.isoformat()  # missing times
    events.append({
        "event_id": new_id("evt"), "account_id": acc, "occurred_at": occurred_s,
        "ingested_at": ingested.isoformat(), "source": source, "event_type": etype,
        "post_id": post_id, "amount": amt, "currency": cur, "text": text,
        "reply_hours": reply_hours,
    })


def add_account(account_type, persona, **f):
    acc = new_id("acc")
    row = {"account_id": acc, "account_type": account_type, "display_name": "",
           "email": "", "handle": "", "company_id": "", "industry": "",
           "company_size": "", "funding_stage": "", "hiring": "", "location": "",
           "crm_stage": "", "first_seen": "", "added_via": "interaction"}
    row.update(f)
    accounts.append(row)
    truth_accounts.append({"account_id": acc, "persona": persona, "duplicate_of": ""})
    return acc


def person_name():
    return rng.choice(FIRST), rng.choice(LAST)


_used_emails = set()


def unique_email(fn, ln):
    while True:
        e = f"{fn.lower()}.{ln.lower()}{rng.randint(1, 999)}@example.com"
        if e not in _used_emails:
            _used_emails.add(e)
            return e


def add_person(persona, company_id="", **f):
    fn, ln = person_name()
    base = dict(display_name=f"{fn} {ln}",
                email=unique_email(fn, ln),
                handle=f"@{fn.lower()}{ln.lower()[:3]}", company_id=company_id,
                location=rng.choice(CITIES),
                first_seen=(START + timedelta(days=rng.randint(0, 300))).isoformat())
    base.update(f)
    return add_account("person", persona, **base)


def days(a, b, step=7, jitter=3):
    d = a
    while d <= b:
        yield min(END, d + timedelta(days=rng.randint(0, jitter)))
        d += timedelta(days=step)


def pick_post(topic=None, platform=None, near=None):
    pool = [p for p in posts if (topic is None or p["topic"] == topic)
            and (platform is None or p["platform"] == platform)
            and (near is None or abs((date.fromisoformat(p["published_on"]) - near).days) <= 10)]
    if not pool:
        pool = [p for p in posts if platform is None or p["platform"] == platform]
    return rng.choice(pool)["post_id"]


# ---------------------------------------------------------------- posts
for d in days(START, END, step=3, jitter=1):
    platform = rng.choice(["linkedin", "linkedin", "substack", "github"])
    topic = rng.choice(TOPICS)
    posts.append({"post_id": f"post_{len(posts) + 1:04d}", "platform": platform,
                  "published_on": d.isoformat(), "topic": topic,
                  "title": f"{topic.capitalize()}: note {len(posts) + 1}"})

# ---------------------------------------------------------------- companies
companies = []
for i in range(40):
    industry = rng.choice(INDUSTRIES)
    companies.append(add_account(
        "company", "company",
        display_name=f"{rng.choice(['Nova', 'Helix', 'Arc', 'Orbit', 'Quanta', 'Ferro', 'Lumen', 'Vector'])}"
                     f"{rng.choice(['Labs', 'Systems', 'Works', 'Tech', 'Dynamics'])} {i + 1}",
        industry=industry if rng.random() > 0.1 else "",
        company_size=rng.choice(["1-10", "11-50", "51-200", "201-1000", ""]),
        funding_stage=rng.choice(["seed", "Series A", "Series B", "bootstrapped", ""]),
        hiring=rng.choice(["yes", "no", ""]),
        location=rng.choice(CITIES),
        first_seen=(START + timedelta(days=rng.randint(0, 250))).isoformat()))

# ---------------------------------------------------------------- background people
PERSONAS = [("lurker", 0.55), ("admirer", 0.18), ("builder", 0.10),
            ("professional", 0.14), ("hater", 0.03)]
RATES = {"lurker": 0.08, "admirer": 0.6, "builder": 0.35, "professional": 0.25, "hater": 0.3}


def choose_persona():
    r, acc = rng.random(), 0
    for p, w in PERSONAS:
        acc += w
        if r < acc:
            return p
    return "lurker"


background = []
for _ in range(1100):
    persona = choose_persona()
    company = rng.choice(companies) if persona == "professional" or rng.random() < 0.15 else ""
    acc = add_person(persona, company_id=company)
    background.append((acc, persona))
    joined = date.fromisoformat(accounts[-1]["first_seen"])
    on_substack = rng.random() < 0.35
    on_github = persona == "builder" or rng.random() < 0.05
    add_event(acc, joined, "linkedin", "follow")
    if on_substack:
        add_event(acc, joined + timedelta(days=rng.randint(0, 30)), "substack", "subscribe")
    paid = on_substack and rng.random() < 0.08
    paid_until = END if rng.random() > 0.3 else joined + timedelta(days=rng.randint(60, 250))
    if paid:
        accounts[-1]["crm_stage"] = "customer"
        for d in days(joined + timedelta(days=14), min(paid_until, END), step=30, jitter=0):
            add_event(acc, d, "stripe", "payment", amount=8)
        if paid_until < END:
            add_event(acc, paid_until, "stripe", "subscription_cancelled")
    if rng.random() < 0.04:
        bought = joined + timedelta(days=rng.randint(5, 200))
        if bought <= END:
            add_event(acc, bought, "gumroad", "purchase", amount=100, text="template_pack")
    for d in days(joined, END):
        if rng.random() < RATES[persona]:
            add_event(acc, d, "linkedin", "like", pick_post(platform="linkedin", near=d))
        if rng.random() < RATES[persona] * 0.25:
            tone = NEG if persona == "hater" else (POS if persona == "admirer" else POS + NEU)
            add_event(acc, d, "linkedin", "comment", pick_post(platform="linkedin", near=d),
                      text=rng.choice(tone))
        if on_substack and rng.random() < RATES[persona] + 0.2:
            add_event(acc, d, "substack", "email_open", pick_post(platform="substack", near=d))
        if on_github and rng.random() < 0.05:
            add_event(acc, d, "github", rng.choice(["star", "fork", "issue_opened"]),
                      pick_post(platform="github", near=d))

# ---------------------------------------------------------------- planted cases
def case(case_id, account_ids, scenario, stage, flag, cause, action):
    cases.append({"case_id": case_id, "account_ids": ";".join(account_ids),
                  "scenario": scenario, "expected_stage": stage, "expected_flag": flag,
                  "expected_cause": cause, "expected_action": action})


# 1 Slow slide: still paying, engagement fading since May
a = add_person("planted", first_seen="2026-02-02", crm_stage="customer")
add_event(a, date(2026, 2, 2), "substack", "subscribe")
for d in days(date(2026, 2, 10), END, step=30, jitter=0):
    add_event(a, d, "stripe", "payment", amount=8)
for d in days(date(2026, 2, 3), END):
    fade = 1.0 if d < date(2026, 5, 1) else max(0.05, 1 - (d - date(2026, 5, 1)).days / 200)
    if rng.random() < fade:
        add_event(a, d, "substack", "email_open", pick_post(platform="substack", near=d))
    if rng.random() < fade * 0.4:
        add_event(a, d, "linkedin", "comment", pick_post(platform="linkedin", near=d),
                  text=rng.choice(POS if d < date(2026, 6, 1) else NEU))
case("C01", [a], "Paying subscriber whose opens and comments fade from May", "customer",
     "slow slide", "engagement falling while still paying",
     "re-engage with content on their topics before renewal; no discount")

# 2 Sudden break: consulting client gives notice
co = add_account("company", "planted", display_name="Ferro Dynamics", industry="advanced materials",
                 company_size="51-200", funding_stage="Series A", hiring="yes",
                 location="Manchester", first_seen="2026-02-15", crm_stage="customer")
sponsor = add_person("planted", company_id=co, first_seen="2026-02-15", crm_stage="customer")
for d in days(date(2026, 3, 1), date(2026, 11, 1), step=30, jitter=0):
    add_event(co, d, "stripe", "payment", amount=2750, text="consulting_retainer")
for d in days(date(2026, 3, 5), date(2026, 11, 10), step=14):
    add_event(sponsor, d, "email", "email_in", text=rng.choice(POS), reply_hours=rng.randint(1, 4))
add_event(sponsor, date(2026, 11, 20), "email", "email_in",
          text="Per our agreement, we are giving 30 days notice to end the retainer.",
          reply_hours=72)
case("C02", [co, sponsor], "Consulting client sends a termination notice after a healthy year",
     "customer", "sudden break", "termination notice",
     "call the sponsor this week to find the cause; plan for £2,750 a month leaving the target")

# 3 Pause, not exit: cancels payment often but stays deeply engaged
a = add_person("planted", first_seen="2026-01-05", crm_stage="former_customer")
add_event(a, date(2026, 1, 5), "substack", "subscribe")
paid_spells = [(date(2026, 1, 6), date(2026, 3, 10)), (date(2026, 4, 2), date(2026, 7, 15)),
               (date(2026, 8, 3), date(2026, 11, 12))]
for s, e in paid_spells:
    for d in days(s, e, step=30, jitter=0):
        add_event(a, d, "stripe", "payment", amount=8)
    add_event(a, e, "stripe", "subscription_cancelled")
for d in days(date(2026, 1, 6), END):
    add_event(a, d, "substack", "email_open", pick_post(platform="substack", near=d))
    if rng.random() < 0.6:
        add_event(a, d, "linkedin", "comment", pick_post(platform="linkedin", near=d),
                  text=rng.choice(POS))
    if rng.random() < 0.2:
        add_event(a, d, "github", rng.choice(["star", "fork"]), pick_post(platform="github", near=d))
case("C03", [a], "Cancels the paid subscription three times but engages every week",
     "former_customer", "pause, not exit", "high value received; payment stops are a habit",
     "keep the value coming; expect them back; no discount")

# 4 Real exit: fading, negative, cancels, silent
a = add_person("planted", first_seen="2026-02-01", crm_stage="former_customer")
add_event(a, date(2026, 2, 1), "substack", "subscribe")
for d in days(date(2026, 2, 5), date(2026, 9, 5), step=30, jitter=0):
    add_event(a, d, "stripe", "payment", amount=8)
for d in days(date(2026, 2, 2), date(2026, 9, 1)):
    if rng.random() < (0.9 if d < date(2026, 6, 1) else 0.2):
        add_event(a, d, "substack", "email_open", pick_post(platform="substack", near=d))
add_event(a, date(2026, 8, 20), "linkedin", "comment", pick_post(platform="linkedin"),
          text="Not useful anymore.")
add_event(a, date(2026, 9, 6), "stripe", "subscription_cancelled")
case("C04", [a], "Engagement fades, negative comment, cancels, then silence",
     "former_customer", "real exit", "low value received and negative feeling",
     "record the reason; do not chase with price")

# 5 Hidden prospect: employee at a funded deep tech company, keeps engaging
hc = add_account("company", "planted", display_name="Orbit Systems", industry="satellite communications",
                 company_size="51-200", funding_stage="Series A", hiring="yes",
                 location="London", first_seen="2026-03-01")
a = add_person("planted", company_id=hc, first_seen="2026-03-01")
for d in days(date(2026, 3, 3), END, step=10):
    add_event(a, d, "linkedin", "comment",
              pick_post(topic="deep tech commercialisation", platform="linkedin"),
              text=rng.choice(POS))
add_event(a, date(2026, 10, 14), "website", "page_view", text="/services/consulting")
add_event(a, date(2026, 10, 15), "email", "email_in",
          text="How would you set this up for a team selling ground stations?", reply_hours=2)
case("C05", [a, hc], "Employee at a funded, hiring deep tech company asks how to set it up",
     "prospect", "consulting opportunity", "positioning matches the consulting offer",
     "reply with a scoped proposal; treat the person as evidence for the company's amount")

# 6 Admirer: loves the work, no company, no budget
a = add_person("planted", first_seen="2026-01-20", location="Bristol")
for d in days(date(2026, 1, 20), END, step=4):
    add_event(a, d, "linkedin", "like", pick_post(platform="linkedin", near=d))
    if rng.random() < 0.5:
        add_event(a, d, "linkedin", "comment", pick_post(platform="linkedin", near=d),
                  text=rng.choice(POS))
case("C06", [a], "Likes and comments on almost everything; no company, never buys",
     "audience", "admirer", "high positive feeling, no buying power",
     "no sales action; low amount; worth keeping as attention")

# 7 Agent acting for a company: repeatedly reads the repos
ac = add_account("company", "planted", display_name="Quanta Works", industry="quantum computing",
                 company_size="11-50", funding_stage="seed", hiring="yes",
                 location="Berlin", first_seen="2026-09-01")
ag = add_account("agent", "planted", display_name="procurement-assistant (Quanta Works)",
                 handle="bot:quanta-procure", company_id=ac, first_seen="2026-09-03")
for d in days(date(2026, 9, 3), END, step=5):
    add_event(ag, d, "github", rng.choice(["repo_read", "readme_fetch", "clone"]),
              pick_post(platform="github"))
case("C07", [ag, ac], "A company's agent keeps reading the repos",
     "prospect", "agent research", "agent evaluating the tools for its company",
     "make the repos easy for agents to assess; count the activity toward the company")

# 8 Conflicting evidence: sponsor pays, nobody there engages
sc = add_account("company", "planted", display_name="Lumen Tech", industry="B2B software",
                 company_size="201-1000", funding_stage="Series B", hiring="no",
                 location="New York", first_seen="2026-04-01", crm_stage="customer")
for d in [date(2026, 5, 4), date(2026, 8, 3), date(2026, 11, 2)]:
    add_event(sc, d, "stripe", "payment", amount=1500, text="newsletter_sponsorship")
case("C08", [sc], "Pays for sponsorships but no one there opens, clicks or replies",
     "customer", "evidence conflicts", "payment says engaged, behaviour says nothing",
     "ask what result they want from the sponsorship before the next renewal")

# 9 Duplicate: same person under two accounts
a = add_person("planted", first_seen="2026-03-10", crm_stage="prospect")
row = accounts[-1]
b = add_account("person", "planted", display_name=row["display_name"].upper(),
                email=row["email"].upper(), handle=row["handle"] + "_",
                location=row["location"], first_seen="2026-06-02")
truth_accounts[-1]["duplicate_of"] = a
for acc in (a, b):
    for d in days(date.fromisoformat(accounts[[x["account_id"] for x in accounts].index(acc)]["first_seen"]),
                  END, step=14):
        add_event(acc, d, "linkedin", "like", pick_post(platform="linkedin", near=d))
case("C09", [a, b], "The same person appears as two accounts; the CRM calls them a prospect but they only like posts", "audience", "duplicate",
     "same name and email in different case", "merge into one account")

# 10 Stale CRM label: says customer, cancelled in May
a = add_person("planted", first_seen="2026-01-15", crm_stage="customer")
for d in days(date(2026, 1, 20), date(2026, 4, 20), step=30, jitter=0):
    add_event(a, d, "stripe", "payment", amount=8)
add_event(a, date(2026, 5, 3), "stripe", "subscription_cancelled")
case("C10", [a], "CRM still says customer; they cancelled in May", "former_customer",
     "stale label", "CRM not updated after cancellation", "correct the stage")

# 11 Hater: still gives attention
a = add_person("planted", first_seen="2026-02-14")
for d in days(date(2026, 2, 14), END, step=9):
    add_event(a, d, "linkedin", "comment", pick_post(platform="linkedin", near=d), text=rng.choice(NEG))
case("C11", [a], "Comments often, always negatively", "audience", "hater",
     "negative feeling, steady attention", "no sales action; watch for a change in situation")

# 12 Missing information: active employees, nothing known about the company
mc = add_account("company", "planted", display_name="Vector 12", first_seen="2026-07-01")
for _ in range(4):
    e = add_person("planted", company_id=mc, first_seen="2026-07-01")
    for d in days(date(2026, 7, 2), END, step=12):
        add_event(e, d, "linkedin", "comment", pick_post(platform="linkedin", near=d), text=rng.choice(POS))
case("C12", [mc], "Four employees engage, but industry, size and funding are unknown",
     "audience", "not enough known", "company details missing",
     "get the company information before estimating an amount")

# 13 Topic cluster: 50 deep tech people engage with one topic in Oct-Nov
cluster = []
deep = [c for c in companies if accounts[[x["account_id"] for x in accounts].index(c)]["industry"] in DEEP_TECH]
for _ in range(50):
    p = add_person("planted", company_id=rng.choice(deep), first_seen="2026-10-01")
    cluster.append(p)
    for d in days(date(2026, 10, 1), date(2026, 11, 30), step=8):
        add_event(p, d, "linkedin", rng.choice(["like", "comment"]),
                  pick_post(topic="deep tech commercialisation", platform="linkedin"),
                  text=rng.choice(POS + NEU))
case("C13", cluster[:3] + ["..."], "50 people at deep tech companies engage with one topic",
     "audience", "topic pattern", "strong interest in deep tech commercialisation",
     "build an offer or partnership around that topic")

# 14 Control: healthy consulting client, nothing should be flagged
hc2 = add_account("company", "planted", display_name="Helix Labs", industry="energy storage",
                  company_size="11-50", funding_stage="Series A", hiring="yes",
                  location="Manchester", first_seen="2026-04-01", crm_stage="customer")
sp2 = add_person("planted", company_id=hc2, first_seen="2026-04-01", crm_stage="customer")
for d in days(date(2026, 4, 1), END, step=30, jitter=0):
    add_event(hc2, d, "stripe", "payment", amount=2750, text="consulting_retainer")
for d in days(date(2026, 4, 3), END, step=10):
    add_event(sp2, d, "email", "email_in", text=rng.choice(POS), reply_hours=rng.randint(1, 3))
case("C14", [hc2, sp2], "Healthy consulting client (control)", "customer", "none",
     "nothing wrong", "no action")

# 15 Aligned but not reached: added from a target list, no interaction at all
reach = []
for i in range(20):
    c = add_account("company", "planted",
                    display_name=f"{rng.choice(['Photon', 'Strata', 'Kelvin', 'Aurora'])} "
                                 f"{rng.choice(['Semiconductors', 'Space', 'Materials', 'Robotics'])} {i + 1}",
                    industry=rng.choice(DEEP_TECH), company_size=rng.choice(["11-50", "51-200"]),
                    funding_stage=rng.choice(["Series A", "Series B"]), hiring="yes",
                    location=rng.choice(CITIES[:-1]), first_seen="2026-12-01",
                    added_via="target_list")
    reach.append(c)
case("C15", reach[:3] + ["..."], "20 funded, hiring deep tech companies added from a target list; no interaction",
     "not_yet_reached", "aligned, no attention", "never been in front of the business",
     "bring them into the audience: content aimed at their topics, outreach, collaborations or events; "
     "measure attention, not sales")

# ---------------------------------------------------------------- the business itself
# The creator is an account too: what they watch, listen to, like and share,
# and who they are close to.
self_acc = add_account("self", "self", display_name="The creator", handle="@creator",
                       location="Manchester", first_seen="2026-01-01")
self_activity, relationships = [], []
SELF_TOPICS = {"AI agents": 0.5, "privacy as a moat": 0.2, "sales automation": 0.1,
               "satcoms vs telecoms": 0.1, "commercial intelligence": 0.05,
               "deep tech commercialisation": 0.05}
followed_companies = rng.sample(companies, 5)
for d in days(START, END, step=2, jitter=1):
    topic = rng.choices(list(SELF_TOPICS), list(SELF_TOPICS.values()))[0]
    platform = rng.choice(["youtube", "linkedin", "x", "spotify", "substack"])
    action = {"youtube": "watched", "spotify": "listened"}.get(platform, rng.choice(["liked", "shared", "read"]))
    self_activity.append({"date": d.isoformat(), "platform": platform, "action": action,
                          "topic": topic,
                          "about_account_id": rng.choice(followed_companies) if rng.random() < 0.15 else ""})

people = [a for a, _ in background]
for p in rng.sample(people, 25):
    relationships.append({"from_account_id": self_acc, "to_account_id": p,
                          "relationship": "close friend", "strength": "close"})
for p in rng.sample(people, 200):
    relationships.append({"from_account_id": self_acc, "to_account_id": p,
                          "relationship": "connection", "strength": "weak"})
for _ in range(120):
    x, y = rng.sample(people, 2)
    relationships.append({"from_account_id": x, "to_account_id": y,
                          "relationship": rng.choice(["colleague", "former colleague", "friend"]),
                          "strength": rng.choice(["close", "weak"])})

# 16 Warm introduction: a close friend works at a company not yet reached
friend = add_person("planted", company_id=reach[0], first_seen="2026-01-01", added_via="relationship")
relationships.append({"from_account_id": self_acc, "to_account_id": friend,
                      "relationship": "close friend", "strength": "close"})
case("C16", [friend, reach[0]], "A close friend works at one of the companies not yet reached",
     "not_yet_reached", "warm introduction route", "close tie inside a target company",
     "ask the friend for an introduction")

# 17 Alignment gap: the audience is heading one way, the creator's attention another
case("C17", [self_acc], "50 deep tech people engage with deep tech commercialisation; "
     "the creator spends under 10% of their own attention on it and half on AI agents",
     "", "alignment gap", "the business's positioning and the audience's are drifting apart",
     "create more on deep tech commercialisation, or decide that audience is not the target")

PRIMED = {"C01": "at risk", "C02": "at risk", "C03": "renew", "C04": "not now",
          "C05": "acquire", "C06": "not now", "C07": "acquire", "C08": "at risk",
          "C09": "", "C10": "", "C11": "not now", "C12": "acquire", "C13": "acquire",
          "C14": "upsell", "C15": "acquire", "C16": "warm introduction", "C17": ""}
for c in cases:
    c["expected_primed_for"] = PRIMED.get(c["case_id"], "")

# ---------------------------------------------------------------- background duplicates
# Ten more people who appear twice, e.g. once from LinkedIn and once from Substack.
idx = {x["account_id"]: x for x in accounts}
for orig, _ in rng.sample(background, 10):
    o = idx[orig]
    dup = add_account("person", "duplicate", display_name=o["display_name"],
                      email=o["email"].replace("@example.com", "@mail.example.com"),
                      handle="", company_id="", location=o["location"],
                      first_seen=o["first_seen"])
    truth_accounts[-1]["duplicate_of"] = orig
    for d in days(date.fromisoformat(o["first_seen"]), END, step=21):
        add_event(dup, d, "substack", "email_open", pick_post(platform="substack", near=d))

# ---------------------------------------------------------------- the record (actions taken)
targets = rng.sample([a for a, p in background if p in ("professional", "admirer", "builder")], 80)
for acc in targets:
    d = START + timedelta(days=rng.randint(30, 330))
    offer = rng.choice(list(OFFERS))
    outcome = rng.choices(["no_reply", "declined", "interested", "bought"], [0.6, 0.2, 0.15, 0.05])[0]
    record.append({"action_id": new_id("act"), "account_id": acc, "date": d.isoformat(),
                   "action": "outreach", "channel": rng.choice(["linkedin_dm", "email"]),
                   "offer": offer, "outcome": outcome if rng.random() > 0.15 else "",
                   "amount_gbp": OFFERS[offer]["price_gbp"] if outcome == "bought" else ""})

# ---------------------------------------------------------------- what the audience posts
# What the people who comment on the creator's posts post about themselves, and whether the
# creator reacted to it. It uses its own random stream, so every file above stays the same.
rng2 = random.Random(SEED + 1)


def days2(a, b, step):
    d = a
    while d <= b:
        yield min(END, d + timedelta(days=rng2.randint(0, 3)))
        d += timedelta(days=step)


OUTSIDE = ["fundraising", "hiring", "events", "personal news"]
RISING = "revenue operations"
acc_idx = {x["account_id"]: x for x in accounts}
commenters = sorted({e["account_id"] for e in events if e["event_type"] == "comment"})
cluster_set = set(cluster)
deep_ids = {c for c in companies if acc_idx[c]["industry"] in DEEP_TECH}
recent = {}
for e in events:
    if e["event_type"] in ("like", "comment") and e["occurred_at"] >= (END - timedelta(days=84)).isoformat():
        recent[e["account_id"]] = recent.get(e["account_id"], 0) + 1
ignored = [p for p in commenters if acc_idx[p].get("company_id") in deep_ids
           and recent.get(p, 0) >= 3 and p not in cluster_set][:8]
ignored_set = set(ignored)
pool = [t for t in TOPICS if t != "privacy as a moat"] + OUTSIDE   # C19: commenters never post about privacy
audience_posts = []
for acc in commenters:
    first = max(START, date.fromisoformat(acc_idx[acc]["first_seen"] or START.isoformat()))
    for d in days2(first, END, step=7 if acc in ignored_set else 14):
        if acc not in ignored_set and rng2.random() < 0.5:
            continue
        ramp = 0.02 if d < date(2026, 8, 1) else min(0.4, 0.02 + (d - date(2026, 8, 1)).days / 300)
        if rng2.random() < ramp:
            subject = RISING                                   # C18: rising among commenters
        elif acc in cluster_set and rng2.random() < 0.6:
            subject = "deep tech commercialisation"            # C17: the deep tech cluster
        else:
            subject = rng2.choice(pool)
        if acc in ignored_set or subject == RISING:
            reaction = ""                                      # C20 and C18: the creator never reacts
        else:
            reaction = rng2.choices(["", "liked", "commented"], [0.87, 0.10, 0.03])[0]
        audience_posts.append({"audience_post_id": f"ap_{len(audience_posts) + 1:05d}", "account_id": acc,
                               "platform": "linkedin", "published_on": d.isoformat(), "subject": subject,
                               "text": f"{subject.capitalize()}: a post by {acc_idx[acc]['display_name'] or acc}",
                               "creator_reaction": reaction})

case("C18", [RISING], "Commenters post more and more about revenue operations from August; "
     "the creator never posts about it or reacts", "", "rising subject in the audience",
     "the audience is moving somewhere the creator isn't", "post about revenue operations and react to those posts")
case("C19", ["privacy as a moat"], "The audience reacts to the creator's privacy posts, but none of them "
     "post about privacy themselves", "", "reaction without positioning",
     "it interests the audience as content, but it isn't where they are heading",
     "keep it as content; don't build an offer on it")
case("C20", ignored, "8 commenters at deep tech companies post every week; the creator never reacts",
     "", "one-way relationship", "they engage with the creator; the creator doesn't engage back",
     "comment on their posts")
cases[-3]["expected_primed_for"] = cases[-2]["expected_primed_for"] = cases[-1]["expected_primed_for"] = ""

# ---------------------------------------------------------------- write
rng.shuffle(events)  # exports rarely arrive in order


def write(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)


write(DATA / "accounts.csv", accounts)
write(DATA / "events.csv", events)
write(DATA / "record.csv", record)
write(DATA / "posts.csv", posts)
write(DATA / "self_activity.csv", self_activity)
write(DATA / "relationships.csv", relationships)
write(DATA / "audience_posts.csv", audience_posts)
(DATA / "target.json").write_text(json.dumps(TARGET, indent=2))
write(TRUTH / "accounts_truth.csv", truth_accounts)
write(TRUTH / "planted_cases.csv", cases)

print(f"accounts {len(accounts)}, events {len(events)}, record {len(record)}, "
      f"posts {len(posts)}, audience posts {len(audience_posts)}, planted cases {len(cases)}")
