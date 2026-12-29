"""Sell engine accounts on o11: the one address o11 calls to price, buy, check, update and end a purchase.

An engine account is a monthly plan. It gives the buyer a private space on this service: their data is
kept, and so is their own learning record, so the engine learns from their outcomes run after run
(the /v2 endpoints in o11_buyers.py). The per-call /v1 endpoints need no account.

Ported from o11's Python seller example (npm @o11/seller, examples/python), with its rules kept:
check the buyer pass before anything else, run each Buy, Update and End at most once, find every
purchase by both its number and its buyer, never let the total pass the limit, and never start a Buy
at or after startBy. Records live in o11_store (Firestore on Cloud Run).

Settings:
  SELLER_ID            the seller ID on o11                          (required to sell)
  SELLER_URL           this endpoint's address exactly as saved on o11, e.g. https://.../o11
  ACCOUNT_PRICE_USD    the monthly price of an engine account        (default 19.00)
  O11_KEYS_URL         only for tests; leave unset in production
"""
import base64
import hashlib
import hmac
import json
import os
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import jwt
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import Response

from .o11_store import store

ISSUER = "https://go.o11.ai"
MAXIMUM_BYTES = 256 * 1024
RUN_SECONDS = 60
CLOCK_SECONDS = 30
USD = re.compile(r"(0|[1-9][0-9]{0,8})(\.[0-9]{1,6})?")
CLAIMS = ["iss", "aud", "sub", "iat", "exp", "jti", "act", "ver", "htm", "htu", "bsh"]
LATE = "It's past the time this had to start by. Nothing was started."
_keys = {}


def seller_id():
    return os.environ.get("SELLER_ID", "")


def seller_url():
    return os.environ.get("SELLER_URL", "")


def price_usd():
    return Decimal(os.environ.get("ACCOUNT_PRICE_USD", "19.00"))


def keys():
    url = os.environ.get("O11_KEYS_URL", f"{ISSUER}/.well-known/o11-buyer-keys.json")
    if url not in _keys:
        # o11's key page refuses Python's default user agent (HTTP 403), so name this program.
        _keys[url] = jwt.PyJWKClient(url, lifespan=300, timeout=5, headers={
            "User-Agent": "commercial-intelligence-engine/1.0 (+https://github.com/Leret7777/commercial-intelligence-engine)"})
    return _keys[url]


class Answer(Exception):
    """Any answer but a 200."""

    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


class Refusal(Answer):
    """A clear no from this seller's rules. Nothing was started or changed."""

    def __init__(self, message):
        super().__init__(422, message)


def body_hash_of(body):
    return base64.urlsafe_b64encode(hashlib.sha256(body).digest()).rstrip(b"=").decode()


def decode_pass(token, required=CLAIMS):
    """Checks the signature with o11's published keys (never a key inside the pass), issuer, audience and expiry."""
    if not token:
        raise Answer(401, "This needs a buyer pass from o11.")
    try:
        header = jwt.get_unverified_header(token)
        if header.get("alg") != "ES256" or header.get("typ") != "o11-buyer-pass+jwt" or not isinstance(header.get("kid"), str):
            raise jwt.InvalidTokenError("wrong kind of pass")
        key = keys().get_signing_key(header["kid"]).key
    except (jwt.PyJWKClientConnectionError, jwt.PyJWKSetError, json.JSONDecodeError) as error:
        raise Answer(503, "Buyer passes can't be checked right now.") from error
    except jwt.PyJWTError as error:
        raise Answer(401, "This buyer pass isn't valid.") from error
    try:
        claims = jwt.decode(token, key, algorithms=["ES256"], issuer=ISSUER, audience=f"urn:o11:seller:{seller_id()}",
                            leeway=CLOCK_SECONDS, options={"require": required, "strict_aud": True})
    except (jwt.PyJWTError, TypeError, ValueError) as error:
        raise Answer(401, "This buyer pass isn't valid, or it has expired.") from error
    texts = all(isinstance(claims.get(n), str) and claims[n] for n in ("sub", "jti", "act", "htm", "htu", "bsh"))
    times = all(type(claims.get(n)) is int for n in ("iat", "exp"))
    if not texts or not times or claims["exp"] - claims["iat"] > 60 or time.time() - claims["iat"] > 60 + CLOCK_SECONDS:
        raise Answer(401, "This buyer pass isn't valid, or it has expired.")
    return claims


def check_pass(token, body):
    claims = decode_pass(token)
    if type(claims.get("ver")) is not int:
        raise Answer(401, "This buyer pass isn't valid.")
    body_hash = body_hash_of(body)
    if claims["htm"] != "POST" or claims["htu"] != seller_url() or not hmac.compare_digest(claims["bsh"].encode(), body_hash.encode()):
        raise Answer(401, "This buyer pass is for a different request.")
    return claims, body_hash


# ---- The request ----


def need(condition):
    if not condition:
        raise Answer(400, "This request doesn't match the o11 seller contract.")


def is_uuid(value):
    try:
        return isinstance(value, str) and str(uuid.UUID(value)) == value.lower()
    except ValueError:
        return False


def read_time(value):
    need(isinstance(value, str))
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        parsed = None
    need(parsed is not None and parsed.tzinfo is not None)
    return parsed


def is_usd(value):
    return isinstance(value, str) and USD.fullmatch(value) is not None


def read_request(body):
    try:
        request = json.loads(body.decode("utf-8"))
    except (ValueError, RecursionError) as error:
        raise Answer(400, "Send JSON.") from error
    need(isinstance(request, dict) and type(request.get("version")) is int and request["version"] == 1)
    need(request.get("test", True) is True)
    buyer, action = request.get("buyer"), request.get("action")
    need(isinstance(buyer, dict) and isinstance(buyer.get("id"), str) and 16 <= len(buyer["id"]) <= 64)
    need(buyer.get("account") in ("person", "workspace") and isinstance(buyer.get("address", ""), str))
    need(action in ("price", "buy", "check", "update", "end"))
    need(action == "price" or is_uuid(request.get("purchaseId")))
    need(action not in ("update", "end") or is_uuid(request.get("operationId")))
    if action in ("price", "buy"):
        need(isinstance(request.get("order"), dict))
    if action == "buy":
        need(isinstance(request.get("terms"), dict) and is_usd(request.get("limit")))
        read_time(request.get("startBy"))
    if action == "end":
        need(request.get("when") in ("now", "period_end"))
    change = request.get("change") if action == "update" else request
    need(isinstance(change, dict) and is_usd(change.get("limit", "0")) and isinstance(change.get("order", {}), dict))
    need(change.get("pause", True) is True and change.get("resume", True) is True)
    if "paidUntil" in change:
        read_time(change["paidUntil"])
    return request


def check_match(claims, request):
    action = request["action"]
    purchase = None if action == "price" else request["purchaseId"]
    operation = request["operationId"] if action in ("update", "end") else purchase if action == "buy" else None
    named = (claims["act"], claims["ver"], claims["sub"], claims.get("pid"), claims.get("oid"), claims.get("adr"))
    if named != (action, request["version"], request["buyer"]["id"], purchase, operation, request["buyer"].get("address")):
        raise Answer(401, "This buyer pass is for a different request.")


# ---- The engine account ----


def money(value):
    return format(value.quantize(Decimal("0.01")), "f")


def check_order(order):
    if order.get("plan", "account") != "account":
        raise Refusal("The only plan is an engine account.")


def charge(total, limit):
    if total > Decimal(limit):
        raise Refusal("This costs more than the approved limit.")
    return money(total)


def state_of(plan):
    return {"report": plan["report"], "status": plan["status"], "total": plan["total"], "currency": "USD",
            "limit": plan["purchase_limit"], "paidUntil": plan["paid_until"],
            "result": {"plan": "account", "use": "Send your data to /v2/data, then call the /v2 endpoints: the engine keeps "
                                                  "your data and learns from the outcomes you record."}}


def put_plan(tx, plan):
    if plan["status"] == "ended" and not plan.get("ended_at"):
        plan["ended_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")   # its data is deleted 90 days later
    tx.put("account", plan["purchase_id"], plan)
    tx.put("buyer", plan["buyer_id"], {"purchase_id": plan["purchase_id"], "status": plan["status"],
                                       "paid_until": plan["paid_until"], "ended_at": plan.get("ended_at"), "test": plan["test"]})
    return state_of(plan)


def find_plan(tx, request):
    """Finds a plan by both its purchase number and its buyer, and pauses or ends it once its paid time runs out."""
    plan = tx.get("account", request["purchaseId"])
    if plan is None or plan["buyer_id"] != request["buyer"]["id"]:
        raise LookupError("A bought plan is missing")
    status = "ended" if plan["end_at_period_end"] else "paused"
    if plan["status"] not in ("ended", status) and read_time(plan["paid_until"]) <= datetime.now(timezone.utc):
        plan.update(status=status, report=plan["report"] + 1)
    return plan


def price(request):
    check_order(request["order"])
    amount = money(price_usd())
    return {"title": "Engine account (monthly)", "charge": "period_start", "currency": "USD", "maximum": amount, "total": amount,
            "period": {"every": "month", "count": 1}, "renews": True,
            "expiresAt": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(timespec="seconds")}


def buy(tx, request):
    check_order(request["order"])
    if "paidUntil" not in request:
        raise Refusal("An engine account needs a paid-until time.")
    return put_plan(tx, {"purchase_id": request["purchaseId"], "buyer_id": request["buyer"]["id"], "test": bool(request.get("test")),
                         "status": "active", "total": charge(price_usd(), request["limit"]), "purchase_limit": request["limit"],
                         "paid_until": request["paidUntil"], "end_at_period_end": False, "report": 1})


def change_plan(tx, request, change):
    plan = find_plan(tx, request)
    if plan["status"] == "ended":
        raise Refusal("This account has ended.")
    change(plan)
    plan["report"] += 1
    return put_plan(tx, plan)


def update(tx, request):
    asked = request["change"]

    def change(plan):
        if "order" in asked:
            check_order(asked["order"])
        plan["purchase_limit"] = asked.get("limit", plan["purchase_limit"])
        if "paidUntil" in asked:   # a later paid-until is a renewal; its price counts now
            if read_time(asked["paidUntil"]) > read_time(plan["paid_until"]):
                plan["status"] = "active"
                plan["total"] = charge(Decimal(plan["total"]) + price_usd(), plan["purchase_limit"])
            plan["paid_until"] = asked["paidUntil"]
        if "pause" in asked or "resume" in asked:
            plan["status"] = "paused" if "pause" in asked else "active"

    return change_plan(tx, request, change)


def end(tx, request):
    return change_plan(tx, request, lambda plan: plan.update({"status": "ended"} if request["when"] == "now"
                                                             else {"end_at_period_end": True}))


WORK = {"buy": buy, "update": update, "end": end}


# ---- Running Buy, Update and End at most once ----


def too_late(request):
    return request["action"] == "buy" and read_time(request["startBy"]) <= datetime.now(timezone.utc)


def reserve(request, number, body_hash):
    """Saves the number, buyer and body hash before anything starts. Returns the saved answer, or this run's version."""
    action, buyer_id = request["action"], request["buyer"]["id"]

    def step(tx):
        saved = tx.get("operation", number)
        if saved:
            if (saved["action"], saved["buyer_id"], saved["body_hash"]) != (action, buyer_id, body_hash):
                raise Answer(422, "This number was already used for a different request.")
            if saved.get("answer") is not None:
                return (saved["status"], saved["answer"]), None
            if saved["running_until"] > time.time():
                raise Answer(409, "This is still running.")
        version = saved["version"] + 1 if saved else 1
        record = {"action": action, "buyer_id": buyer_id, "body_hash": body_hash, "version": version,
                  "running_until": time.time() + RUN_SECONDS, "status": None, "answer": None}
        if too_late(request):
            record.update(status=422, answer={"message": LATE})
            tx.put("operation", number, record)
            return (422, {"message": LATE}), None
        tx.put("operation", number, record)
        return None, version

    return store().run(step)


def finish_with(number, version, request, work):
    def step(tx):
        saved = tx.get("operation", number)
        if not saved or saved["version"] != version or saved.get("answer") is not None:
            raise Answer(409, "This is still running.")
        if too_late(request):
            raise Refusal(LATE)
        answer = work(tx, request)
        tx.put("operation", number, {**saved, "status": 200, "answer": answer})
        return 200, answer

    return store().run(step)


def refuse_with(number, version, refusal):
    def step(tx):
        saved = tx.get("operation", number)
        if not saved or saved["version"] != version or saved.get("answer") is not None:
            raise Answer(409, "This is still running.")
        answer = {"message": refusal.message}
        tx.put("operation", number, {**saved, "status": refusal.status, "answer": answer})
        return refusal.status, answer

    return store().run(step)


def run_once(request, body_hash, work):
    number = request["purchaseId"] if request["action"] == "buy" else request["operationId"]
    saved, version = reserve(request, number, body_hash)
    if saved:
        return saved
    try:
        return finish_with(number, version, request, work)
    except Refusal as refusal:
        return refuse_with(number, version, refusal)


def is_bought(request):
    """Whether this buyer bought it. Someone else's purchase looks exactly like one that doesn't exist."""
    saved = store().run(lambda tx: tx.get("operation", request["purchaseId"]))
    if saved and (saved["action"] != "buy" or saved["buyer_id"] != request["buyer"]["id"]):
        return False
    if saved and saved.get("answer") is None and saved["running_until"] > time.time():
        raise Answer(409, "This is still running.")
    return saved is not None and saved["status"] == 200


def check(request):
    return store().run(lambda tx: put_plan(tx, find_plan(tx, request)))


def answer_request(token, body):
    claims, body_hash = check_pass(token, body)
    request = read_request(body)
    check_match(claims, request)
    action = request["action"]
    if action == "price":
        return 200, price(request)
    if action != "buy" and not is_bought(request):
        return (200, {"status": "not_found"}) if action == "check" else (404, {"message": "Purchase not found."})
    return (200, check(request)) if action == "check" else run_once(request, body_hash, WORK[action])


def _reply(status, answer):
    headers = {"Cache-Control": "no-store"}
    if status == 503:
        headers["Retry-After"] = "30"
    return Response(json.dumps(answer), status_code=status, media_type="application/json", headers=headers)


async def endpoint(request: Request):
    if not seller_id() or not seller_url():
        return _reply(503, {"message": "Selling isn't set up on this service."})
    length = request.headers.get("content-length", "")
    if not length.isdigit():
        return _reply(411, {"message": "Send the body's length."})
    if int(length) > MAXIMUM_BYTES:
        return _reply(413, {"message": "Keep the request under 256 KB."})
    body = await request.body()
    if len(body) > MAXIMUM_BYTES:
        return _reply(413, {"message": "Keep the request under 256 KB."})
    from .o11_buyers import clean_up_if_due
    await run_in_threadpool(clean_up_if_due)
    try:
        status, answer = await run_in_threadpool(answer_request, request.headers.get("o11-buyer-pass"), body)
    except Answer as error:
        status, answer = error.status, {"message": error.message}
    except Exception as error:   # it may have worked: o11 asks again and never sees the details
        print(f"o11 seller error: {error!r}")
        status, answer = 500, {"message": "Something went wrong."}
    return _reply(status, answer)
