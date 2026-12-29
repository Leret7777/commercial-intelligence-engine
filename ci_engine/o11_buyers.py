"""The /v2 endpoints: the same engine, for a buyer with an engine account on o11.

The buyer sends their data once (/v2/data). It is kept in their own folder, and so is their own learning
record: next-actions and check-actions record what was recommended, record-outcome says what happened,
and the engine's learned weights for that buyer get better run after run. Nothing is shared between buyers.

Every call carries an O11-Buyer-Pass from o11, checked before the body is read further: o11's signature,
this seller, the exact method, address and body, and a pass used once only. The pass's buyer ID (sub) is
the only thing that chooses whose data is used. The buyer must have an active engine account (o11_seller).

Settings:
  BUYERS_DIR     folder for buyers' data and learning records   (default /data/buyers, the bucket on Cloud Run)
  SELLER_ID, SELLER_URL as in o11_seller: the public address is SELLER_URL's origin
"""
import hashlib
import hmac
import json
import os
import shutil
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from . import api
from .learning import Record
from .normalise import load
from .o11_seller import Answer, body_hash_of, decode_pass, read_time, seller_id, seller_url
from .o11_store import store

PASS_CLAIMS = ["iss", "aud", "sub", "iat", "exp", "jti", "act", "htm", "htu", "bsh"]


def buyers_dir():
    return Path(os.environ.get("BUYERS_DIR", "/data/buyers"))


def folder_for(buyer_id):
    """A buyer's folder, named by a hash of their ID so no ID can reach outside BUYERS_DIR."""
    return buyers_dir() / hashlib.sha256(buyer_id.encode()).hexdigest()[:32]


def check_call_pass(request, body):
    """Returns the buyer ID from a valid, unused call pass for exactly this request."""
    claims = decode_pass(request.headers.get("o11-buyer-pass"), PASS_CLAIMS)
    origin = "{0.scheme}://{0.netloc}".format(urlsplit(seller_url()))
    address = origin + request.url.path + (f"?{request.url.query}" if request.url.query else "")
    if claims["act"] != "call" or claims["htm"] != request.method or claims["htu"] != address \
            or not hmac.compare_digest(claims["bsh"].encode(), body_hash_of(body).encode()):
        raise Answer(401, "This buyer pass is for a different request.")

    def use_once(tx):
        if tx.get("pass", claims["jti"]):
            raise Answer(401, "This buyer pass was already used.")
        tx.put("pass", claims["jti"], {"expires": claims["exp"]})
        return tx.get("buyer", claims["sub"])

    account = store().run(use_once)
    active = account and account["status"] == "active" and read_time(account["paid_until"]) > datetime.now(timezone.utc)
    if not active:
        raise Answer(403, "This needs an active engine account. Buy one on o11 first.")
    return claims["sub"]


def _json(body, status=200):
    return Response(json.dumps(body, default=str), status_code=status, media_type="application/json",
                    headers={"Cache-Control": "no-store"})


def _body_of(raw):
    if len(raw) > api.MAX_BYTES:
        raise api.BadRequest(f"request is larger than {api.MAX_BYTES // 1_000_000} MB")
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        raise api.BadRequest("request body must be JSON")
    if not isinstance(body, dict):
        raise api.BadRequest("request body must be a JSON object")
    return body


def _guarded(work):
    """Check the pass and account, then run work(buyer_folder, body)."""
    async def handler(request: Request):
        api._count(f"v2:{request.url.path.rsplit('/', 1)[-1]}")
        raw = await request.body()
        try:
            buyer = await run_in_threadpool(check_call_pass, request, raw)
            body = _body_of(raw)
            return _json(await run_in_threadpool(work, folder_for(buyer), body))
        except Answer as err:
            return _json({"error": err.message}, err.status)
        except api.BadRequest as err:
            return _json({"error": str(err)}, 400)
        except (KeyError, ValueError, TypeError) as err:
            return _json({"error": f"the engine couldn't read this data: {err}"}, 400)
    return handler


def save_data(folder, body):
    """Replace the buyer's data. It is checked by loading it before the old data is replaced."""
    trial = Path(tempfile.mkdtemp(prefix="ci-buyer-"))
    try:
        api._write_folder(body, trial)
        data = load(str(trial), str(api.SOURCE))
        target = folder / "data"
        folder.mkdir(parents=True, exist_ok=True)
        if target.exists():
            shutil.rmtree(target)
        shutil.copytree(trial, target)
        return {"saved": True, "accounts": len(data.accounts), "events": len(data.events),
                "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    finally:
        shutil.rmtree(trial, ignore_errors=True)


def on_saved_data(work):
    def run(folder, body):
        if not (folder / "data" / "target.json").exists():
            raise api.BadRequest("no data saved yet: send it to /v2/data first")
        learn = folder / "learning"
        learn.mkdir(parents=True, exist_ok=True)
        data = load(str(folder / "data"), str(api.SOURCE))
        return work(data, api._as_of(body), body, learn=str(learn))
    return run


def record_outcome(folder, body):
    rid = body.get("recommendation_id")
    if not isinstance(rid, str) or not isinstance(body.get("done"), bool):
        raise api.BadRequest("recommendation_id (text) and done (true or false) are needed; worked and note are optional")
    try:
        return {"recorded": Record(str(folder / "learning")).told(rid, body["done"], body.get("worked"), str(body.get("note") or ""))}
    except ValueError as err:
        raise api.BadRequest(str(err))


def learning(folder, body):
    rec = Record(str(folder / "learning"), readonly=True)
    now = datetime.now()
    open_recs = [{"id": r["id"], **b} for r, b in zip(rec.open(now), rec.open_for_brain(now))]   # ids, for record-outcome
    return {"weights": rec.weights, "recent_results": rec.judged[-20:], "open": open_recs,
            "relevance_by_run": rec.relevance[-20:]}


routes = [
    Route("/v2/data", _guarded(save_data), methods=["POST"]),
    Route("/v2/reality-check", _guarded(on_saved_data(api.reality_check)), methods=["POST"]),
    Route("/v2/positioning", _guarded(on_saved_data(api.positioning)), methods=["POST"]),
    Route("/v2/accounts", _guarded(on_saved_data(api.accounts)), methods=["POST"]),
    Route("/v2/gaps", _guarded(on_saved_data(api.gaps)), methods=["POST"]),
    Route("/v2/experience", _guarded(on_saved_data(api.experience)), methods=["POST"]),
    Route("/v2/brain-context", _guarded(on_saved_data(api.brain_context)), methods=["POST"]),
    Route("/v2/check-actions", _guarded(on_saved_data(api.check_actions)), methods=["POST"]),
    Route("/v2/next-actions", _guarded(on_saved_data(api.next_actions)), methods=["POST"]),
    Route("/v2/record-outcome", _guarded(record_outcome), methods=["POST"]),
    Route("/v2/learning", _guarded(learning), methods=["POST"]),
]
