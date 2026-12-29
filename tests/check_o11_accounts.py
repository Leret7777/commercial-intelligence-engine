"""Checks for engine accounts on o11: buying one through /o11, then the /v2 endpoints with buyer passes.

o11's own checker covers the /o11 address in full (see tests/README or run:
  npx o11-seller-check --url http://localhost:3000/o11 --seller commercial-intelligence-engine --order '{}' --supports update,pause,end).
This file signs its own passes with a test key, the way o11 does, and checks what only this engine does:
each buyer's data and learning record are kept apart, passes work once and for one request only, and an
account must be active. Run: python3 tests/check_o11_accounts.py
"""
import base64
import hashlib
import json
import os
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import jwt
from cryptography.hazmat.primitives.asymmetric import ec

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

# A test signing key, published the way o11 publishes its own.
KEY = ec.generate_private_key(ec.SECP256R1())
JWK = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(KEY.public_key()))
JWK.update(kid="test-key", alg="ES256", use="sig")


class Keys(BaseHTTPRequestHandler):
    def do_GET(self):
        data = json.dumps({"keys": [JWK]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


keys_server = HTTPServer(("127.0.0.1", 0), Keys)
threading.Thread(target=keys_server.serve_forever, daemon=True).start()

WORK = Path(tempfile.mkdtemp(prefix="ci-accounts-test-"))
SELLER = "commercial-intelligence-engine"
os.environ.update({
    "O11_KEYS_URL": f"http://127.0.0.1:{keys_server.server_port}/keys", "SELLER_ID": SELLER,
    "SELLER_URL": "http://testserver/o11", "O11_STORE": f"sqlite:{WORK / 'store.sqlite'}", "BUYERS_DIR": str(WORK / "buyers"),
    "CI_DATA": str(ROOT / "synthetic" / "data"), "CI_SOURCE": str(ROOT / "sources" / "synthetic_csv.json"),
    "CI_API_KEY": "owner-key", "CI_API_PUBLIC_KEY": "public-key",
})
os.environ.pop("CI_LEARN", None)
os.environ.pop("CI_MODEL", None)

from starlette.testclient import TestClient  # noqa: E402

from ci_engine import api, server  # noqa: E402
from stand_in_brain import stand_in  # noqa: E402

passed = failed = 0


def body_from_folder():
    """The synthetic business in the API's standard shape."""
    import csv
    folder = ROOT / "synthetic" / "data"
    body = {"target": json.loads((folder / "target.json").read_text()), "as_of": "2026-12-08"}
    for section in api.SECTIONS:
        back = {v: k for k, v in api.MAPPING[section]["columns"].items()}
        with open(folder / api.MAPPING[section]["file"], newline="") as f:
            body[section] = [{back[c]: v for c, v in row.items() if c in back and v != ""} for row in csv.DictReader(f)]
    return body


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"  ok    {name}")
    else:
        failed += 1
        print(f"  FAIL  {name} {detail}")


def bsh(raw):
    return base64.urlsafe_b64encode(hashlib.sha256(raw).digest()).rstrip(b"=").decode()


def sign(claims):
    now = int(time.time())
    base = {"iss": "https://go.o11.ai", "aud": f"urn:o11:seller:{SELLER}", "iat": now, "exp": now + 60, "jti": str(uuid.uuid4())}
    return jwt.encode({**base, **claims}, KEY, algorithm="ES256", headers={"kid": "test-key", "typ": "o11-buyer-pass+jwt"})


def call(client, path, buyer, body, key="public-key", tamper=None, reuse=None):
    raw = json.dumps(body).encode()
    claims = {"sub": buyer, "act": "call", "htm": "POST", "htu": f"http://testserver{path}", "bsh": bsh(raw)}
    if tamper:
        claims.update(tamper)
    token = reuse or sign(claims)
    headers = {"O11-Buyer-Pass": token, "Content-Type": "application/json"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    return client.post(path, content=raw, headers=headers), token


def buy(client, buyer):
    purchase = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    request = {"version": 1, "action": "buy", "buyer": {"id": buyer, "account": "person"}, "purchaseId": purchase,
               "order": {}, "terms": {}, "limit": "19.00", "startBy": (now + timedelta(minutes=2)).isoformat(),
               "paidUntil": (now + timedelta(days=30)).isoformat()}
    raw = json.dumps(request).encode()
    token = sign({"sub": buyer, "act": "buy", "ver": 1, "pid": purchase, "oid": purchase, "htm": "POST",
                  "htu": "http://testserver/o11", "bsh": bsh(raw)})
    r = client.post("/o11", content=raw, headers={"O11-Buyer-Pass": token, "Content-Type": "application/json"})
    return r, purchase


def end(client, buyer, purchase):
    op = str(uuid.uuid4())
    request = {"version": 1, "action": "end", "buyer": {"id": buyer, "account": "person"}, "purchaseId": purchase,
               "operationId": op, "when": "now"}
    raw = json.dumps(request).encode()
    token = sign({"sub": buyer, "act": "end", "ver": 1, "pid": purchase, "oid": op, "htm": "POST",
                  "htu": "http://testserver/o11", "bsh": bsh(raw)})
    return client.post("/o11", content=raw, headers={"O11-Buyer-Pass": token, "Content-Type": "application/json"})


client = TestClient(server.app())
client.__enter__()
data = body_from_folder()
A, B, C = "buyer-a-" + "1" * 12, "buyer-b-" + "2" * 12, "buyer-c-" + "3" * 12

print("Buying an account")
r, purchase_a = buy(client, A)
check("o11 can open an account (no service key needed on /o11)", r.status_code == 200 and r.json()["status"] == "active", r.text[:200])
check("it costs $19.00 a month", r.json().get("total") == "19.00")

print("Who can call /v2")
r, _ = call(client, "/v2/data", C, data)
check("a buyer with no account is turned away", r.status_code == 403, r.status_code)
r, _ = call(client, "/v2/data", A, data, key=None)
check("the service key is still needed", r.status_code == 401)
r, _ = call(client, "/v2/data", A, data, key="owner-key", tamper={"aud": "urn:o11:seller:someone-else"})
check("a pass for another seller is refused", r.status_code == 401)
r, _ = call(client, "/v2/data", A, data, tamper={"htu": "http://testserver/v2/learning"})
check("a pass for another address is refused", r.status_code == 401)
r, _ = call(client, "/v2/data", A, data, tamper={"bsh": bsh(b"{}")})
check("a pass for another body is refused", r.status_code == 401)
r, _ = call(client, "/v2/data", A, data, tamper={"act": "buy"})
check("a checkout pass can't be used for a call", r.status_code == 401)

print("Saving data and using it")
r, used = call(client, "/v2/data", A, data)
check("the buyer's data is saved", r.status_code == 200 and r.json()["saved"], r.text[:200])
r, _ = call(client, "/v2/data", A, data, reuse=used)
check("the same pass can't be used twice", r.status_code == 401)
body = {"as_of": data["as_of"]}
r, _ = call(client, "/v2/reality-check", A, body)
direct = client.post("/v1/reality-check", json=data, headers={"Authorization": "Bearer public-key"}).json()
check("reality check runs on the saved data", r.status_code == 200 and r.json()["result"]["verdict"] == direct["result"]["verdict"],
      r.text[:200])
for path in ("/v2/positioning", "/v2/accounts", "/v2/gaps", "/v2/experience"):
    r, _ = call(client, path, A, body)
    check(f"{path} answers", r.status_code == 200, r.text[:200])

print("The engine learns for this buyer")
r, _ = call(client, "/v2/brain-context", A, body)
ctx = r.json()["context"]
chosen = json.loads(stand_in("Context: " + json.dumps(ctx)))["actions"]
r, _ = call(client, "/v2/check-actions", A, {**body, "actions": chosen})
accepted = r.json().get("accepted") or []
check("the buyer's model's actions are checked and priced", r.status_code == 200 and accepted, r.text[:200])
r, _ = call(client, "/v2/learning", A, {})
open_recs = r.json().get("open") or []
check("they are kept as open recommendations to learn from", r.status_code == 200 and len(open_recs) > 0, r.text[:200])
rid = open_recs[0]["id"] if open_recs else "none"
r, _ = call(client, "/v2/record-outcome", A, {"recommendation_id": rid, "done": True, "worked": True, "note": "signed"})
check("the buyer can say what happened", r.status_code == 200 and r.json().get("recorded"), r.text[:200])
api.model_from_env = lambda: stand_in
r, _ = call(client, "/v2/next-actions", A, body)
check("next actions run on the saved data", r.status_code == 200 and r.json()["actions"], r.text[:200])

print("Buyers are kept apart")
r, _ = buy(client, B)
r, _ = call(client, "/v2/reality-check", B, body)
check("another buyer can't reach the first buyer's data", r.status_code == 400 and "no data saved" in r.json()["error"], r.text[:200])
r, _ = call(client, "/v2/learning", B, {})
check("another buyer has their own, empty learning record", r.status_code == 200 and not r.json()["open"])
r, _ = call(client, "/v2/data", B, {**data, "accounts": data["accounts"][:50]})
r, _ = call(client, "/v2/accounts", B, body)
check("each buyer's answers come from their own data", r.status_code == 200 and r.json()["accounts_scored"] <= 60, r.text[:200])
folders = sorted(p.name for p in (WORK / "buyers").iterdir())
check("each buyer has their own folder, named by a hash", len(folders) == 2 and all(len(f) == 32 for f in folders), folders)

print("An ended account")
r = end(client, A, purchase_a)
check("o11 can end the account", r.status_code == 200 and r.json()["status"] == "ended", r.text[:200])
r, _ = call(client, "/v2/reality-check", A, body)
check("after it ends, /v2 turns the buyer away", r.status_code == 403)

print("The 90-day policy")
from ci_engine import o11_buyers  # noqa: E402
folder_a, folder_b = o11_buyers.folder_for(A), o11_buyers.folder_for(B)
check("an ended account's data is kept at first", folder_a.exists())
soon = datetime.now(timezone.utc) + timedelta(days=89)
check("the clean-up keeps it before 90 days", not o11_buyers.clean_up(soon) and folder_a.exists())
later = datetime.now(timezone.utc) + timedelta(days=91)
gone = o11_buyers.clean_up(later)
check("after 90 days it is deleted", A in gone and not folder_a.exists(), gone)
check("an account still within its paid time is kept", B not in gone and folder_b.exists())
check("the clean-up doesn't delete twice", o11_buyers.clean_up(later) == [])

client.__exit__(None, None, None)
keys_server.shutdown()
print(f"\n{passed} passed, {failed} failed")
sys.exit(1 if failed else 0)
