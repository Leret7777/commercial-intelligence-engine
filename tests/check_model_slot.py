"""Checks the model slot without calling any real model.

Stand-in models play the parts: one that answers honestly, one that makes up a quote, one
that replies with junk, one whose service is down. The engine must keep honest answers,
throw away the others and fall back to the word list, and never send a customer's
messages along with another customer's.

  python3 tests/check_model_slot.py
"""
import json
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ci_engine import reader  # noqa: E402
from ci_engine.normalise import load  # noqa: E402
from ci_engine.reality import run  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
AS_OF = datetime(2026, 12, 8, 23, 59, 59)
BREAK = "acc_01142"   # planted sudden break: Ferro Dynamics
checks = []


def data():
    return load(ROOT / "synthetic/data", ROOT / "sources/synthetic_csv.json")


def messages_in(prompt):
    part = prompt.split("Messages (oldest first):\n", 1)[1].rsplit("\n\nWhy is this customer", 1)[0]
    return json.loads(part)


def honest(prompt):
    msgs = messages_in(prompt)
    if not msgs:
        return json.dumps({"reason": "Not clear from the evidence.", "quotes": []})
    return json.dumps({"reason": "Their last message says it.", "quotes": [msgs[-1]["text"]]})
honest.label = "stand-in:honest"


def why_of(result, acc):
    return next(a["why"] for a in result["experience"]["at_risk"] if a["account_id"] == acc)


# 1. No model: the word list answers, with the leaving words as the quote
r, _ = run(data(), AS_OF)
w = why_of(r, BREAK)
checks.append(("no model: word list answers", w["by"] == "word list"))
checks.append(("no model: leaving words quoted", any("30 days notice" in q for q in w["quotes"])))

# 2. An honest model is kept
r, _ = run(data(), AS_OF, ask=honest)
w = why_of(r, BREAK)
checks.append(("honest model kept", w["by"] == "stand-in:honest" and "model_rejected" not in w))

# 3. A model that makes up a quote is thrown away
def liar(prompt):
    return json.dumps({"reason": "They hate the price.", "quotes": ["your prices are far too high"]})
r, _ = run(data(), AS_OF, ask=liar)
w = why_of(r, BREAK)
checks.append(("made-up quote rejected, word list used", w["by"] == "word list" and "quote not found" in w["model_rejected"]))

# 4. A reason with nothing to back it is thrown away
r, _ = run(data(), AS_OF, ask=lambda p: json.dumps({"reason": "They are unhappy.", "quotes": []}))
checks.append(("unbacked reason rejected", "no quotes" in why_of(r, BREAK)["model_rejected"]))

# 5. Junk and a failed service both fall back, and the run still finishes
r, _ = run(data(), AS_OF, ask=lambda p: "Sure! Here is my analysis...")
checks.append(("junk reply rejected", why_of(r, BREAK)["by"] == "word list"))
def down(prompt):
    raise TimeoutError("service down")
r, _ = run(data(), AS_OF, ask=down)
checks.append(("service down: run still finishes", "model call failed" in why_of(r, BREAK)["model_rejected"]))

# 6. Each customer's prompt holds only its own messages
seen = {}
def spy(prompt):
    name = json.loads(prompt.split("Facts (worked out by code, exact):\n", 1)[1].split("\n\nMessages", 1)[0])["name"]
    seen[name] = prompt
    return honest(prompt)
r, _ = run(data(), AS_OF, ask=spy)
others = [p for n, p in seen.items() if n != "Ferro Dynamics"]
checks.append(("no customer sees another's messages", "Ferro Dynamics" in seen and
               "notice to end" in seen["Ferro Dynamics"] and not any("notice to end" in p for p in others)))

# 7. The cap on how many customers go to the model
calls = []
d = data()
res, basket = run(d, AS_OF)
stats = reader.explain(d, basket, [dict(a) for a in res["experience"]["at_risk"]], AS_OF,
                       ask=lambda p: calls.append(1) or honest(p), limit=2)
checks.append(("cap respected", len(calls) == 2 and stats.get("word list", 0) == len(res["experience"]["at_risk"]) - 2))

# 8. Settings: each service gets the right address and key header, and the key never shows in the prompt
sent = []
real_post = reader._post
reader._post = lambda url, body, headers: sent.append((url, body, headers)) or {
    "content": [{"text": "{}"}], "candidates": [{"content": {"parts": [{"text": "{}"}]}}],
    "choices": [{"message": {"content": "{}"}}]}
try:
    checks.append(("no CI_MODEL: word list", reader.model_from_env({}) is None))
    reader.model_from_env({"CI_MODEL": "anthropic", "CI_MODEL_NAME": "m", "CI_MODEL_KEY": "k1"})("hi")
    reader.model_from_env({"CI_MODEL": "gemini", "CI_MODEL_NAME": "g", "CI_MODEL_KEY": "k2"})("hi")
    reader.model_from_env({"CI_MODEL": "openai", "CI_MODEL_NAME": "llama3",
                           "CI_MODEL_URL": "http://localhost:11434/v1"})("hi")
    (a_url, a_body, a_h), (g_url, _, g_h), (o_url, _, o_h) = sent
    checks.append(("anthropic request", a_url.endswith("/v1/messages") and a_h["x-api-key"] == "k1"
                   and "k1" not in json.dumps(a_body)))
    checks.append(("gemini request", "/models/g:generateContent" in g_url and g_h["x-goog-api-key"] == "k2"))
    checks.append(("own model, no key", o_url == "http://localhost:11434/v1/chat/completions" and "authorization" not in o_h))
    try:
        reader.model_from_env({"CI_MODEL": "mystery", "CI_MODEL_NAME": "x"})
        checks.append(("unknown service refused", False))
    except ValueError:
        checks.append(("unknown service refused", True))
finally:
    reader._post = real_post

for name, ok in checks:
    print(("PASS " if ok else "FAIL ") + name)
passed = sum(ok for _, ok in checks)
print(f"\n{passed} of {len(checks)} model slot checks passed")
sys.exit(0 if passed == len(checks) else 1)
