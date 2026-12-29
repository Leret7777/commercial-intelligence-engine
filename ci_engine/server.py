"""The engine as a live service: an MCP server agents can call.

Two ways to use it:
  - Your own model is the brain. Call get_brain_context: it returns the brain's instructions and
    everything the code has worked out. Your model decides, then calls submit_actions: the code
    checks each choice, prices it against the target, and records it. Later, record_outcome says
    what happened where the data can't, and get_learning shows what has been learned.
  - Ask the engine's own questions directly: run_reality_check, get_gaps, get_accounts, ...

No tool changes the business's data. Only submit_actions and record_outcome write, and only to
the learning record. Every call needs the access key, and every call is counted (tool, time and
which key, never what was asked) so the owner can see how the service is used: get_usage.

Settings (environment variables):
  CI_DATA      folder holding the data          (required)
  CI_SOURCE    mapping file for that data       (required)
  CI_API_KEY   access key callers must send      (required unless CI_ALLOW_NO_KEY=1 for local testing)
  CI_API_PUBLIC_KEY  a second key that opens only the /v1 and /v2 endpoints, never the owner's data (optional)
  SELLER_ID, SELLER_URL, O11_STORE, BUYERS_DIR, ACCOUNT_PRICE_USD   selling engine accounts on o11 (o11_seller.py)
  O11_WEBSITE_CHECK  '/path|contents' of o11's website-verification file (optional)
  CI_AS_OF     date to judge from, YYYY-MM-DD    (optional; default today)
  CI_LEARN     private folder for the learning record   (optional; without it nothing is kept)
  CI_USAGE     file the usage count is written to        (optional)
  PORT         port to listen on                 (default 8080)

Callers send the key as  Authorization: Bearer <key>  or  X-API-Key: <key>.
Run locally:  CI_DATA=synthetic/data CI_SOURCE=sources/synthetic_csv.json CI_API_KEY=test python3 -m ci_engine.server
"""
import contextvars
import hashlib
import hmac
import json
import os
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from .helm import BRAIN
from .learning import Record
from .normalise import load
from .reader import model_from_env
from .reality import action_text, run
from .think import brain_actions_text, think
from .helm import _brief
from .reality import gbp

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True)
WRITES_RECORD = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False)
_caller = contextvars.ContextVar("caller", default="none")


def _used(tool):
    """Count a call: which tool, when, and a fingerprint of the key that made it. Never the arguments."""
    path = os.environ.get("CI_USAGE")
    if not path:
        return
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a") as f:
            f.write(json.dumps({"at": datetime.now().isoformat(timespec="seconds"), "tool": tool,
                                "caller": _caller.get()}) + "\n")
    except OSError:
        pass   # counting must never break a call
STAGES = ["not_yet_reached", "audience", "prospect", "customer", "former_customer"]

server = MCPServer(
    name="commercial-intelligence-engine",
    instructions=(
        "Starts from a business's revenue target and works back to actions. "
        "To act as the engine's brain: call get_brain_context, follow its instructions to choose actions, "
        "then call submit_actions so the code checks, prices and records them. "
        "For a quick answer: run_reality_check. Numbers come from the engine's calculations: repeat them "
        "as given, never recalculate."
    ),
)


def _think(as_of=None, choices=None, record=False):
    data = load(os.environ["CI_DATA"], os.environ["CI_SOURCE"])
    return think(data, _as_of(as_of), choices=choices, learn_dir=os.environ.get("CI_LEARN"), record=record)


def _as_of(as_of):
    value = as_of or os.environ.get("CI_AS_OF")
    return datetime.fromisoformat(value + "T23:59:59") if value else None


def _run(as_of=None, explain=False, keep_all=False):
    """explain=True lets the plugged-in model, if any, say why. Only the two actions that show
    the why use it, so the other actions stay fast and cost nothing."""
    data = load(os.environ["CI_DATA"], os.environ["CI_SOURCE"])
    return run(data, _as_of(as_of), ask=model_from_env() if explain else None, keep_all=keep_all)


def _entry(acc_id, b):
    a = b.account
    return {
        "account_id": acc_id, "type": a.type, "name": a.name, "company_id": a.company_id,
        "stage": b.stage, "feeling": b.feeling, "paid_last_12m_gbp": round(b.paid_12m, 2),
        "offers": sorted(b.offers), "after_cancel": b.after_cancel or None,
        "stale_crm_label": a.crm_stage if b.stale_label else None,
        "merged_duplicates": a.merged_ids, "events": b.events, "notes": b.notes,
    }


@server.tool(annotations=READ_ONLY)
def run_reality_check(as_of: str | None = None) -> dict:
    """Full reality check against the revenue target: verdict, where the business stands, the gap,
    the route mix, leaving customers, the basket by stage, and a plain message for a person.
    as_of: optional date to judge from, YYYY-MM-DD."""
    _used("run_reality_check")
    result, _ = _run(as_of, explain=True)
    return {"message": action_text(result), "result": result}


@server.tool(annotations=READ_ONLY)
def judge_ambition(as_of: str | None = None) -> dict:
    """Whether the target is too ambitious, realistic or not ambitious enough, with the numbers behind it."""
    _used("judge_ambition")
    r, _ = _run(as_of)
    s, p, b = r["standing"], r["plan"], r["basket"]
    return {
        "verdict": r["verdict"], "target_gbp": r["target"]["target_gbp"],
        "expected_next_year_gbp": s["expected_next_year"], "gap_gbp": p["gap"],
        "best_reachable_gbp": round(s["expected_next_year"] + p["max_extra_from_evidence"], 2),
        "left_after_mix_gbp": p["left_after_mix"],
        "revenue_per_reached_account_now_gbp": b["revenue_per_reached_account_now"],
        "revenue_per_reached_account_needed_gbp": b["revenue_per_reached_account_needed"],
        "assumptions": r["assumptions"],
    }


@server.tool(annotations=READ_ONLY)
def plan_routes(as_of: str | None = None) -> dict:
    """Every route to the target (tested or not, value per hour, fits the hours or not), the mix built from
    tested routes, what is left, and untested routes that could fill it."""
    _used("plan_routes")
    r, _ = _run(as_of)
    return {"free_hours_per_year": r["plan"]["free_hours_per_year"], **r["plan"]}


@server.tool(annotations=READ_ONLY)
def data_quality() -> dict:
    """What the engine had to fix in the data: duplicates merged, unreadable amounts, missing or late times,
    unknown event types, future-dated events, and out-of-date stage labels."""
    _used("data_quality")
    r, _ = _run()
    return {"data_cleaning": r["data_cleaning"], "stale_crm_labels": r["basket"]["stale_crm_labels"]}


@server.tool(annotations=READ_ONLY)
def get_basket(stage: str | None = None, limit: int = 50, as_of: str | None = None) -> dict:
    """Accounts in the basket, optionally only one stage (not_yet_reached, audience, prospect, customer,
    former_customer), largest payers first. Returns stage counts and up to `limit` accounts (max 500)."""
    _used("get_basket")
    if stage and stage not in STAGES:
        return {"error": f"stage must be one of {STAGES}"}
    r, basket = _run(as_of)
    rows = [_entry(i, b) for i, b in basket.items() if not stage or b.stage == stage]
    rows.sort(key=lambda x: -x["paid_last_12m_gbp"])
    return {"stages": r["basket"]["stages"], "matching": len(rows), "accounts": rows[:max(1, min(limit, 500))]}


@server.tool(annotations=READ_ONLY)
def get_account(account_id: str, as_of: str | None = None) -> dict:
    """One account: stage, feeling, its one amount and confidence with the evidence behind it, what it is
    primed for, its positioning and relevance to you, its experience, flags, any "no" on record, and the
    hours it costs to win and deliver."""
    _used("get_account")
    out = _think(as_of)
    readings = out["_readings"]
    for i, r in readings.items():
        merged = next((f["detail"].split(", ") for f in r["flags"] if f["flag"] == "duplicates merged"), [])
        if i == account_id or account_id in merged:
            return {**_brief(r), "offers": r["offers"], "flags": r["flags"], "nos": r["nos"],
                    "evidence_for_company": r.get("evidence_for_company", [])}
    return {"error": f"no account {account_id}"}


@server.tool(annotations=READ_ONLY)
def get_experience(status: str | None = None, as_of: str | None = None) -> dict:
    """Experience in place of churn: each customer's experience score from facts (value received,
    relationship, delivery and service where available), slow slide or sudden break, the cause, and the
    revenue at risk against the target. Customers at risk also get 'why': the reason, the exact quotes it
    rests on, and what answered (the word list, or the plugged-in model after its quotes were checked).
    status: optional filter (healthy, slow slide, sudden break, not enough data)."""
    _used("get_experience")
    r, _ = _run(as_of, explain=True, keep_all=True)
    x = dict(r["experience"])
    rows = [a for a in x.pop("all") if not status or a["status"] == status]
    rows.sort(key=lambda a: -(a["revenue_at_risk_gbp"] or 0))
    x.pop("at_risk")
    return {**x, "accounts": rows}


@server.tool(annotations=READ_ONLY)
def get_brain_context(as_of: str | None = None) -> dict:
    """For your own model to be the engine's brain: the brain's standing instructions, and everything the code
    has worked out (target, routes, gaps, accounts by what they are primed for, positioning and relevance,
    the actions you can choose, what has been learned, and recommendations still open). Decide, then call
    submit_actions with your choices."""
    _used("get_brain_context")
    out = _think(as_of)
    return {"instructions": BRAIN, "context": out["_context"]}


@server.tool(annotations=WRITES_RECORD)
def submit_actions(actions: list[dict], as_of: str | None = None) -> dict:
    """Hand back the actions your model chose (in the shape the instructions give). The code checks each one
    against the data, prices it in money a year against the gap and in hours, cuts the set to the hours free,
    and records the accepted ones in the learning record to be judged later. Returns accepted and rejected
    actions with reasons, and a plain message."""
    _used("submit_actions")
    out = _think(as_of, choices=actions, record=True)
    return {"accepted": out["actions"], "rejected": out["rejected"],
            "message": "\n".join(brain_actions_text(out, gbp))}


@server.tool(annotations=WRITES_RECORD)
def record_outcome(recommendation_id: str, done: bool, worked: bool | None = None, note: str = "") -> dict:
    """Say what happened to a recommendation, for what the data can't show (a call, a meeting, a no).
    A no is evidence: it teaches the engine as much as a yes."""
    _used("record_outcome")
    folder = os.environ.get("CI_LEARN")
    if not folder:
        return {"error": "this service keeps no learning record (CI_LEARN is not set)"}
    try:
        return {"recorded": Record(folder).told(recommendation_id, done, worked, note)}
    except ValueError as err:
        return {"error": str(err)}


@server.tool(annotations=READ_ONLY)
def get_learning() -> dict:
    """What the engine has learned: for each kind of action, the chance it works, how often it gets done and
    how results compared with what was expected (the learned weights, with their version); the latest results;
    recommendations still open; and how relevance between the business and its audience has moved run by run."""
    _used("get_learning")
    rec = Record(os.environ.get("CI_LEARN"), readonly=True)
    return {"weights": rec.weights, "recent_results": rec.judged[-20:],
            "open": rec.open_for_brain(datetime.now()), "relevance_by_run": rec.relevance[-20:]}


@server.tool(annotations=READ_ONLY)
def get_gaps(as_of: str | None = None) -> dict:
    """The "ask why" findings: each gap between the basket and the target with its reason, the accounts or
    subjects involved, what is at stake, and what to do about it. Includes patterns across the basket,
    positioning the business can't serve, alignment gaps, people who never hear back, and warm introductions."""
    _used("get_gaps")
    return {"gaps": _think(as_of)["gaps"]}


@server.tool(annotations=READ_ONLY)
def get_accounts(primed_for: str | None = None, flag: str | None = None, limit: int = 25,
                 as_of: str | None = None) -> dict:
    """Accounts with their one amount, confidence, what they are primed for, positioning and cost. Filter by
    primed_for (acquire, upsell, cross-sell, renew, warm introduction, at risk, not now) or by flag (evidence
    disagrees, not enough known, stale CRM label, duplicates merged). Largest amount first; up to 200."""
    _used("get_accounts")
    out = _think(as_of)
    rows = [r for r in out["_readings"].values()
            if (not primed_for or primed_for in r["primed_for"]) and (not flag or any(f["flag"] == flag for f in r["flags"]))]
    rows.sort(key=lambda r: -r["amount_gbp"])
    return {"summary": out["accounts_summary"], "matching": len(rows),
            "accounts": [_brief(r) for r in rows[:max(1, min(limit, 200))]]}


@server.tool(annotations=READ_ONLY)
def get_relevance(as_of: str | None = None) -> dict:
    """How the business's positioning and its audience's overlap, read from what each side does: relevance now,
    before and window by window; each subject's share on both sides and which way the audience is moving;
    and people who engage with the business but never hear back."""
    _used("get_relevance")
    ctx = _think(as_of)["_context"]
    return {"relevance": ctx["relevance"], "subjects": ctx["subjects"], "one_way": ctx["one_way"]}


@server.tool(annotations=READ_ONLY)
def get_usage(days: int = 30) -> dict:
    """How the service has been used over the last `days` days: calls per tool, per day and per key
    (a fingerprint, never the key). Arguments and answers are never kept."""
    _used("get_usage")
    path = os.environ.get("CI_USAGE")
    if not path or not Path(path).exists():
        return {"error": "no usage recorded (CI_USAGE is not set or nothing has been called)"}
    since = (datetime.now() - timedelta(days=max(1, days))).isoformat()
    rows = [json.loads(l) for l in Path(path).read_text().splitlines() if l.strip()]
    rows = [r for r in rows if r["at"] >= since]
    return {"calls": len(rows), "by_tool": dict(Counter(r["tool"] for r in rows).most_common()),
            "by_day": dict(sorted(Counter(r["at"][:10] for r in rows).items())),
            "by_caller": dict(Counter(r["caller"] for r in rows).most_common())}


class RequireKey(BaseHTTPMiddleware):
    """Every request needs the access key, except the health check."""

    async def dispatch(self, request, call_next):
        if request.url.path == "/health":
            return JSONResponse({"ok": True})
        if request.url.path == _seller_path() or (_website_check() and request.url.path == _website_check()[0]):
            return await call_next(request)   # o11's checkout address checks its own buyer pass; the website check is public
        expected = os.environ.get("CI_API_KEY", "")
        public = os.environ.get("CI_API_PUBLIC_KEY", "")
        if not expected and os.environ.get("CI_ALLOW_NO_KEY") == "1":
            return await call_next(request)
        sent = request.headers.get("x-api-key") or ""
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            sent = auth[7:]
        # The owner's key opens everything. The public key (for a marketplace such as o11) opens only the
        # bring-your-own-data endpoints, never the MCP tools that read the owner's own data.
        owner_ok = bool(expected) and hmac.compare_digest(sent, expected)
        public_ok = bool(public) and request.url.path.startswith(("/v1/", "/v2/")) and hmac.compare_digest(sent, public)
        if not (owner_ok or public_ok):
            return JSONResponse({"error": "missing or wrong access key"}, status_code=401)
        _caller.set(hashlib.sha256(sent.encode()).hexdigest()[:8])
        return await call_next(request)


def _seller_path():
    from urllib.parse import urlsplit
    return urlsplit(os.environ.get("SELLER_URL", "")).path or "/o11"


def _website_check():
    """O11_WEBSITE_CHECK='/path-o11-gives|contents' serves o11's website-verification file at that path."""
    value = os.environ.get("O11_WEBSITE_CHECK", "")
    if "|" not in value or not value.startswith("/"):
        return None
    path, contents = value.split("|", 1)
    return path, contents


def app():
    # Host checks are for servers on a person's own computer; behind Cloud Run the access key protects it.
    a = server.streamable_http_app(
        stateless_http=True, json_response=True, host="0.0.0.0",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
    from starlette.responses import PlainTextResponse
    from starlette.routing import Route
    from . import api, o11_buyers, o11_seller
    api._count = _used
    a.router.routes.extend(api.routes)          # bring-your-own-data endpoints, behind the same key
    a.router.routes.extend(o11_buyers.routes)   # engine-account endpoints: key plus the buyer's o11 pass
    a.router.routes.append(Route(_seller_path(), o11_seller.endpoint, methods=["POST"]))   # o11's checkout address
    check = _website_check()
    if check:   # the file o11 reads to verify that this website is ours
        a.router.routes.append(Route(check[0], lambda request: PlainTextResponse(check[1]), methods=["GET"]))
    a.add_middleware(RequireKey)
    return a


def main():
    import uvicorn
    for name in ("CI_DATA", "CI_SOURCE"):
        if not os.environ.get(name):
            raise SystemExit(f"Set {name} (see ci_engine/server.py)")
    if not os.environ.get("CI_API_KEY") and os.environ.get("CI_ALLOW_NO_KEY") != "1":
        raise SystemExit("Set CI_API_KEY, the access key callers must send")
    uvicorn.run(app(), host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))


if __name__ == "__main__":
    main()
