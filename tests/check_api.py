"""Checks for the bring-your-own-data API (ci_engine/api.py).

Sends the synthetic business through each endpoint as JSON and checks the answers match what the engine
gives when it reads the same data from its folder; that nothing is left behind; that the key is needed;
and that bad input gets a plain 400. Run: python3 tests/check_api.py
"""
import csv
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
os.environ["CI_DATA"] = str(ROOT / "synthetic" / "data")
os.environ["CI_SOURCE"] = str(ROOT / "sources" / "synthetic_csv.json")
os.environ["CI_API_KEY"] = "test-key"
os.environ["CI_API_PUBLIC_KEY"] = "public-key"
os.environ.pop("CI_MODEL", None)
os.environ.pop("CI_LEARN", None)

from starlette.testclient import TestClient  # noqa: E402

from ci_engine import api, server  # noqa: E402
from ci_engine.normalise import load  # noqa: E402
from ci_engine.reality import run  # noqa: E402
from ci_engine.think import think  # noqa: E402
from datetime import datetime  # noqa: E402
from stand_in_brain import stand_in  # noqa: E402

AS_OF = "2026-12-08"
passed = failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"  ok    {name}")
    else:
        failed += 1
        print(f"  FAIL  {name} {detail}")


def body_from_folder():
    """The synthetic business in the API's standard shape."""
    folder = ROOT / "synthetic" / "data"
    body = {"target": json.loads((folder / "target.json").read_text()), "as_of": AS_OF}
    for section in api.SECTIONS:
        cols = api.MAPPING[section]["columns"]
        back = {v: k for k, v in cols.items()}
        with open(folder / api.MAPPING[section]["file"], newline="") as f:
            body[section] = [{back[c]: v for c, v in row.items() if c in back and v != ""} for row in csv.DictReader(f)]
    return body


client = TestClient(server.app())
client.__enter__()   # starts the MCP side too, so its key check can be tested
key = {"Authorization": "Bearer test-key"}
body = body_from_folder()
when = datetime.fromisoformat(AS_OF + "T23:59:59")
direct = load(os.environ["CI_DATA"], os.environ["CI_SOURCE"])
before = set(Path(tempfile.gettempdir()).glob("ci-call-*"))

print("Access")
r = client.post("/v1/reality-check", json=body)
check("no key is refused", r.status_code == 401)
r = client.post("/v1/reality-check", json=body, headers={"X-API-Key": "wrong"})
check("wrong key is refused", r.status_code == 401)

r = client.post("/v1/reality-check", json=body, headers={"Authorization": "Bearer public-key"})
check("the public key opens /v1", r.status_code == 200, r.text[:200])
r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                headers={"Authorization": "Bearer public-key", "Accept": "application/json, text/event-stream"})
check("the public key does not open the owner's MCP tools", r.status_code == 401, r.status_code)
r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                headers={"Authorization": "Bearer test-key", "Accept": "application/json, text/event-stream"})
check("the owner's key still opens the MCP tools", r.status_code == 200, r.status_code)

print("Reality check")
r = client.post("/v1/reality-check", json=body, headers=key)
check("answers 200", r.status_code == 200, r.text[:200])
want, _ = run(direct, when)
got = r.json()["result"]
check("same verdict as reading the folder", got["verdict"] == want["verdict"], f"{got['verdict']} vs {want['verdict']}")
check("same gap as reading the folder", got["plan"]["gap"] == want["plan"]["gap"])
check("has a plain message", len(r.json()["message"]) > 40)

print("Positioning")
r = client.post("/v1/positioning", json=body, headers=key)
want_ctx = think(direct, when, learn_dir=None, record=False)["_context"]
check("answers 200", r.status_code == 200, r.text[:200])
check("same relevance now", r.json()["relevance"]["now"] == want_ctx["relevance"]["now"])
check("subjects listed", len(r.json()["subjects"]) > 0)

print("Accounts")
r = client.post("/v1/accounts", json={**body, "limit": 10}, headers=key)
check("answers 200", r.status_code == 200, r.text[:200])
a = r.json()
check("counts every account scored", a["accounts_scored"] >= len(body["accounts"]) * 0.9, a["accounts_scored"])
check("returns at most the limit", len(a["accounts"]) == 10)
amounts = [x["amount_gbp"] for x in a["accounts"]]
check("largest amount first", amounts == sorted(amounts, reverse=True))
r = client.post("/v1/accounts", json={**body, "primed_for": "upsell", "limit": 500}, headers=key)
check("primed_for filter works", all("upsell" in x["primed_for"] for x in r.json()["accounts"]))

print("Next actions")
r = client.post("/v1/next-actions", json=body, headers=key)
check("without a model it says so, plainly", r.status_code == 400 and "model" in r.json()["error"])
api.model_from_env = lambda: stand_in
r = client.post("/v1/next-actions", json=body, headers=key)
check("with a model it answers 200", r.status_code == 200, r.text[:300])
n = r.json()
check("returns checked actions", len(n["actions"]) > 0, n.get("problem"))
check("each action carries a value or a reason", all("why" in x or "worth_gbp" in x or "kind" in x for x in n["actions"]))
check("nothing written to a learning record", not os.environ.get("CI_LEARN"))

print("Gaps")
r = client.post("/v1/gaps", json=body, headers=key)
want_gaps = think(direct, when, learn_dir=None, record=False)["gaps"]
check("answers 200", r.status_code == 200, r.text[:200])
check("same gaps as reading the folder", [g["reason"] for g in r.json()["gaps"]] == [g["reason"] for g in want_gaps])

print("Customer experience scorer")
r = client.post("/v1/experience", json=body, headers=key)
check("answers 200", r.status_code == 200, r.text[:200])
x = r.json()
check("scores customers", x["customers_scored"] > 0)
risk = [a["revenue_at_risk_gbp"] or 0 for a in x["accounts"]]
check("most revenue at risk first", risk == sorted(risk, reverse=True))
r = client.post("/v1/experience", json={**body, "status": "sudden break"}, headers=key)
check("status filter works", all(a["status"] == "sudden break" for a in r.json()["accounts"]))

print("Bring your own model: brain context, then check actions")
r = client.post("/v1/brain-context", json=body, headers=key)
check("answers 200", r.status_code == 200, r.text[:200])
ctx = r.json()
check("gives the brain's instructions", "revenue target" in ctx["instructions"])
check("gives the actions the caller may choose", len(ctx["context"]["actions_you_can_choose"]) > 0)
chosen = json.loads(stand_in("Context: " + json.dumps(ctx["context"])))["actions"]   # the caller's own model
r = client.post("/v1/check-actions", json={**body, "actions": chosen}, headers=key)
check("checking the caller's choices answers 200", r.status_code == 200, r.text[:300])
check("accepted ones come back priced", all("value_gbp_a_year" in a for a in r.json()["accepted"]) and r.json()["accepted"])
r = client.post("/v1/check-actions", json={**body, "actions": [{"kind": "not_a_kind", "why": "x", "evidence": []}]}, headers=key)
check("an action outside the catalogue is rejected with a reason", r.status_code == 200 and r.json()["rejected"])
r = client.post("/v1/check-actions", json=body, headers=key)
check("no actions is a 400", r.status_code == 400)

print("Inspect")
rows = [{"Email": f"p{i}@example.com", "Subscribed at": "2026-03-0" + str(1 + i % 9), "Plan": "paid" if i % 3 else "free"}
        for i in range(30)]
r = client.post("/v1/inspect", json={"files": [{"name": "email_list.csv", "rows": rows}]}, headers=key)
check("answers 200", r.status_code == 200, r.text[:200])
f = r.json()["files"][0]
check("finds the email column", any(c["name"] == "Email" and c["holds"] == "email" for c in f["columns"]))
check("drafts an accounts mapping", f["section"] == "accounts")
check("never returns a value it read", "p1@example.com" not in r.text)

print("Bad input")
r = client.post("/v1/reality-check", content=b"not json", headers=key)
check("non-JSON is a 400", r.status_code == 400)
r = client.post("/v1/reality-check", json={"accounts": [{"id": "a"}]}, headers=key)
check("missing target is a 400 that says so", r.status_code == 400 and "target" in r.json()["error"])
r = client.post("/v1/reality-check", json={"target": body["target"]}, headers=key)
check("no accounts is a 400", r.status_code == 400)
r = client.post("/v1/reality-check", json={**body, "accounts": [{}] * (api.LIMITS["accounts"] + 1)}, headers=key)
check("too many accounts is a 400", r.status_code == 400)
r = client.post("/v1/reality-check", json={**body, "as_of": "next week"}, headers=key)
check("a bad date is a 400", r.status_code == 400)

print("Nothing kept")
after = set(Path(tempfile.gettempdir()).glob("ci-call-*"))
check("no temporary copies left", after == before, [str(p) for p in after - before])

client.__exit__(None, None, None)
print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
