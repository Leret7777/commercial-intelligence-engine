"""The engine as a plain web API where each call brings its own data.

The MCP server (server.py) answers questions about one business: the owner's, from the data folder it
was started with. This API is for everyone else. A caller sends a business's target and records in the
request, the engine works on a private temporary copy, sends the answer back, and deletes the copy.
Nothing is kept: no data, no answers, no learning record. Only the count of calls (which endpoint,
when, which key) is written, as for the MCP tools.

Endpoints (all POST, JSON in and out, same access key as the MCP server):
  /v1/inspect        column names and a few rows of a file -> what each column holds and a draft mapping
  /v1/reality-check  target + records -> verdict, gap, routes and a plain message
  /v1/positioning    target + records -> how the business's positioning and its audience's overlap
  /v1/accounts       target + records -> each account's amount, confidence and what it is primed for
  /v1/next-actions   target + records -> the model chooses actions, the code checks and prices them
  /v1/gaps           target + records -> the "ask why" findings: why each part of the target isn't being hit
  /v1/experience     target + records -> customer experience scorer: each customer's score, slow slide or
                     sudden break, the cause and the revenue at risk (in place of churn)
  /v1/brain-context  target + records -> the brain's instructions and everything the code worked out, for
                     the caller's own model to choose actions
  /v1/check-actions  target + records + actions the caller's model chose -> each checked and priced

The records use the engine's standard shape (field names below). `target` is the same object as
target.json: target_gbp, period and catalogue are needed; see synthetic/data/target.json.
"""
import csv
import json
import shutil
import tempfile
from datetime import datetime
from pathlib import Path

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from . import inspect as inspector
from .helm import BRAIN, _brief
from .normalise import load
from .reader import model_from_env
from .reality import action_text, gbp, run
from .think import brain_actions_text, think

SOURCE = Path(__file__).resolve().parent.parent / "sources" / "synthetic_csv.json"
MAPPING = json.loads(SOURCE.read_text())
SECTIONS = [k for k, v in MAPPING.items() if isinstance(v, dict) and v.get("columns")]
FIELDS = {k: list(MAPPING[k]["columns"]) for k in SECTIONS}
EVENT_TYPES = sorted(MAPPING["events"].get("types", {}))
MAX_BYTES = 20_000_000
LIMITS = {"accounts": 10_000, "events": 200_000}
MAX_ROWS = 100_000
_count = lambda name: None   # replaced by server.app() so calls are counted like the MCP tools


class BadRequest(Exception):
    pass


def _json(body, status=200):
    return Response(json.dumps(body, default=str), status_code=status, media_type="application/json")


async def _body(request: Request):
    raw = await request.body()
    if len(raw) > MAX_BYTES:
        raise BadRequest(f"request is larger than {MAX_BYTES // 1_000_000} MB")
    try:
        body = json.loads(raw or b"{}")
    except ValueError:
        raise BadRequest("request body must be JSON")
    if not isinstance(body, dict):
        raise BadRequest("request body must be a JSON object")
    return body


def _as_of(body):
    value = body.get("as_of")
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value) + "T23:59:59")
    except ValueError:
        raise BadRequest("as_of must be a date, YYYY-MM-DD")


def _write_folder(body, folder):
    """Write the caller's records as the files the standard mapping reads."""
    target = body.get("target")
    if not isinstance(target, dict) or "target_gbp" not in target or "catalogue" not in target:
        raise BadRequest("target is needed, with at least target_gbp, period and catalogue (see synthetic/data/target.json)")
    (folder / "target.json").write_text(json.dumps(target))
    for section in SECTIONS:
        rows = body.get(section) or []
        if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
            raise BadRequest(f"{section} must be a list of objects")
        cap = LIMITS.get(section, MAX_ROWS)
        if len(rows) > cap:
            raise BadRequest(f"{section}: at most {cap} rows per call")
        columns = MAPPING[section]["columns"]
        with open(folder / MAPPING[section]["file"], "w", newline="") as f:
            w = csv.writer(f)
            w.writerow([columns[k] for k in FIELDS[section]])
            for r in rows:
                w.writerow(["" if r.get(k) is None else r.get(k) for k in FIELDS[section]])
    if not body.get("accounts"):
        raise BadRequest("accounts is needed: at least one account")


def _with_data(work):
    """Run `work(data, as_of, body)` on a temporary copy of the caller's data, then delete the copy."""
    async def handler(request: Request):
        name = request.url.path.rsplit("/", 1)[-1]
        _count(f"api:{name}")
        folder = Path(tempfile.mkdtemp(prefix="ci-call-"))
        try:
            body = await _body(request)
            _write_folder(body, folder)
            as_of = _as_of(body)
            answer = await run_in_threadpool(lambda: work(load(str(folder), str(SOURCE)), as_of, body))
            return _json(answer)
        except BadRequest as err:
            return _json({"error": str(err)}, 400)
        except (KeyError, ValueError, TypeError) as err:
            return _json({"error": f"the engine couldn't read this data: {err}"}, 400)
        finally:
            shutil.rmtree(folder, ignore_errors=True)
    return handler


def reality_check(data, as_of, body, learn=None):
    result, _ = run(data, as_of, ask=None)
    return {"message": action_text(result), "result": result}


def positioning(data, as_of, body, learn=None):
    ctx = think(data, as_of, learn_dir=learn, record=False)["_context"]
    return {"relevance": ctx["relevance"], "subjects": ctx["subjects"], "one_way": ctx["one_way"]}


def accounts(data, as_of, body, learn=None):
    out = think(data, as_of, learn_dir=learn, record=False)
    rows = sorted(out["_readings"].values(), key=lambda r: -r["amount_gbp"])
    primed = body.get("primed_for")
    if primed:
        rows = [r for r in rows if primed in r["primed_for"]]
    limit = max(1, min(int(body.get("limit") or 200), LIMITS["accounts"]))
    return {"accounts_scored": len(out["_readings"]), "summary": out["accounts_summary"],
            "matching": len(rows), "accounts": [_brief(r) for r in rows[:limit]]}


def next_actions(data, as_of, body, learn=None):
    ask = model_from_env()
    if ask is None:
        raise BadRequest("this service has no model plugged in, so it can't choose actions")
    out = think(data, as_of, ask=ask, learn_dir=learn, record=bool(learn))   # with an account, the run is recorded to learn from
    return {"actions": out["actions"], "rejected": out["rejected"], "problem": out["brain_problem"],
            "message": "\n".join(brain_actions_text(out, gbp)), "where_you_stand": action_text(out["result"])}


def gaps(data, as_of, body, learn=None):
    return {"gaps": think(data, as_of, learn_dir=learn, record=False)["gaps"]}


def experience(data, as_of, body, learn=None):
    result, _ = run(data, as_of, ask=None, keep_all=True)
    x = dict(result["experience"])
    rows = x.pop("all")
    x.pop("at_risk", None)
    status = body.get("status")
    if status:
        rows = [a for a in rows if a["status"] == status]
    rows.sort(key=lambda a: -(a["revenue_at_risk_gbp"] or 0))
    return {**x, "customers_scored": len(rows), "accounts": rows}


def brain_context(data, as_of, body, learn=None):
    out = think(data, as_of, learn_dir=learn, record=False)
    return {"instructions": BRAIN, "context": out["_context"]}


def check_actions(data, as_of, body, learn=None):
    chosen = body.get("actions")
    if not isinstance(chosen, list) or not chosen or any(not isinstance(a, dict) for a in chosen):
        raise BadRequest("actions is needed: the list your model chose, in the shape the brain's instructions give")
    out = think(data, as_of, choices=chosen[:20], learn_dir=learn, record=bool(learn))
    return {"accepted": out["actions"], "rejected": out["rejected"],
            "message": "\n".join(brain_actions_text(out, gbp))}


async def inspect_files(request: Request):
    """Say what each column holds and draft a mapping. Values are read to judge their kind, never returned."""
    _count("api:inspect")
    try:
        body = await _body(request)
        files = body.get("files")
        if not isinstance(files, list) or not files or len(files) > 20:
            raise BadRequest("files is needed: 1 to 20 files, each {name, rows}")
        answer = []
        for f in files:
            name, rows = str(f.get("name") or "file.csv"), f.get("rows")
            if not isinstance(rows, list) or not rows or any(not isinstance(r, dict) for r in rows):
                raise BadRequest(f"{name}: rows must be a list of objects")
            rows = rows[:200]
            columns = list(dict.fromkeys(c for r in rows for c in r))
            kinds = {c: inspector.kind_of([r.get(c) for r in rows]) for c in columns}
            section, spec = inspector.draft_spec(name, columns, kinds, rows)
            answer.append({"name": name, "columns": [{"name": c, "holds": kinds[c]} for c in columns],
                           "section": section, "draft_mapping": spec})
        return _json({"files": answer, "event_types": EVENT_TYPES})
    except BadRequest as err:
        return _json({"error": str(err)}, 400)


routes = [
    Route("/v1/inspect", inspect_files, methods=["POST"]),
    Route("/v1/reality-check", _with_data(reality_check), methods=["POST"]),
    Route("/v1/positioning", _with_data(positioning), methods=["POST"]),
    Route("/v1/accounts", _with_data(accounts), methods=["POST"]),
    Route("/v1/next-actions", _with_data(next_actions), methods=["POST"]),
    Route("/v1/gaps", _with_data(gaps), methods=["POST"]),
    Route("/v1/experience", _with_data(experience), methods=["POST"]),
    Route("/v1/brain-context", _with_data(brain_context), methods=["POST"]),
    Route("/v1/check-actions", _with_data(check_actions), methods=["POST"]),
]
