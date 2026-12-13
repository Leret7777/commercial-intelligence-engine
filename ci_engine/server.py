"""The engine as a live service: an MCP server agents can call.

Each tool is one of the engine's actions. Every tool only reads; nothing an agent
calls can change the data. Every call needs the access key.

Settings (environment variables):
  CI_DATA      folder holding the data          (required)
  CI_SOURCE    mapping file for that data       (required)
  CI_API_KEY   access key callers must send      (required unless CI_ALLOW_NO_KEY=1 for local testing)
  CI_AS_OF     date to judge from, YYYY-MM-DD    (optional; default today)
  PORT         port to listen on                 (default 8080)

Callers send the key as  Authorization: Bearer <key>  or  X-API-Key: <key>.
Run locally:  CI_DATA=synthetic/data CI_SOURCE=sources/synthetic_csv.json CI_API_KEY=test python3 -m ci_engine.server
"""
import hmac
import os
from datetime import datetime

from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from .normalise import load
from .reader import model_from_env
from .reality import action_text, run

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True)
STAGES = ["not_yet_reached", "audience", "prospect", "customer", "former_customer"]

server = MCPServer(
    name="commercial-intelligence-engine",
    instructions=(
        "Starts from a business's revenue target and works back to actions. "
        "Use run_reality_check first; it returns the verdict, the gap and a plain message. "
        "Numbers come from the engine's calculations: repeat them as given, never recalculate."
    ),
)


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
    result, _ = _run(as_of, explain=True)
    return {"message": action_text(result), "result": result}


@server.tool(annotations=READ_ONLY)
def judge_ambition(as_of: str | None = None) -> dict:
    """Whether the target is too ambitious, realistic or not ambitious enough, with the numbers behind it."""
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
    r, _ = _run(as_of)
    return {"free_hours_per_year": r["plan"]["free_hours_per_year"], **r["plan"]}


@server.tool(annotations=READ_ONLY)
def data_quality() -> dict:
    """What the engine had to fix in the data: duplicates merged, unreadable amounts, missing or late times,
    unknown event types, future-dated events, and out-of-date stage labels."""
    r, _ = _run()
    return {"data_cleaning": r["data_cleaning"], "stale_crm_labels": r["basket"]["stale_crm_labels"]}


@server.tool(annotations=READ_ONLY)
def get_basket(stage: str | None = None, limit: int = 50, as_of: str | None = None) -> dict:
    """Accounts in the basket, optionally only one stage (not_yet_reached, audience, prospect, customer,
    former_customer), largest payers first. Returns stage counts and up to `limit` accounts (max 500)."""
    if stage and stage not in STAGES:
        return {"error": f"stage must be one of {STAGES}"}
    r, basket = _run(as_of)
    rows = [_entry(i, b) for i, b in basket.items() if not stage or b.stage == stage]
    rows.sort(key=lambda x: -x["paid_last_12m_gbp"])
    return {"stages": r["basket"]["stages"], "matching": len(rows), "accounts": rows[:max(1, min(limit, 500))]}


@server.tool(annotations=READ_ONLY)
def get_account(account_id: str, as_of: str | None = None) -> dict:
    """One account: stage, feeling, what it paid, pause or exit if it cancelled, stale labels, linked company."""
    _, basket = _run(as_of)
    for i, b in basket.items():
        if i == account_id or account_id in b.account.merged_ids:
            return _entry(i, b)
    return {"error": f"no account {account_id}"}


@server.tool(annotations=READ_ONLY)
def get_experience(status: str | None = None, as_of: str | None = None) -> dict:
    """Experience in place of churn: each customer's experience score from facts (value received,
    relationship, delivery and service where available), slow slide or sudden break, the cause, and the
    revenue at risk against the target. Customers at risk also get 'why': the reason, the exact quotes it
    rests on, and what answered (the word list, or the plugged-in model after its quotes were checked).
    status: optional filter (healthy, slow slide, sudden break, not enough data)."""
    r, _ = _run(as_of, explain=True, keep_all=True)
    x = dict(r["experience"])
    rows = [a for a in x.pop("all") if not status or a["status"] == status]
    rows.sort(key=lambda a: -(a["revenue_at_risk_gbp"] or 0))
    x.pop("at_risk")
    return {**x, "accounts": rows}


class RequireKey(BaseHTTPMiddleware):
    """Every request needs the access key, except the health check."""

    async def dispatch(self, request, call_next):
        if request.url.path == "/health":
            return JSONResponse({"ok": True})
        expected = os.environ.get("CI_API_KEY", "")
        if not expected and os.environ.get("CI_ALLOW_NO_KEY") == "1":
            return await call_next(request)
        sent = request.headers.get("x-api-key") or ""
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer "):
            sent = auth[7:]
        if not expected or not hmac.compare_digest(sent, expected):
            return JSONResponse({"error": "missing or wrong access key"}, status_code=401)
        return await call_next(request)


def app():
    # Host checks are for servers on a person's own computer; behind Cloud Run the access key protects it.
    a = server.streamable_http_app(
        stateless_http=True, json_response=True, host="0.0.0.0",
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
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
