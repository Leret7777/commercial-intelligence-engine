"""The model slot: where a model of your choice reads the evidence and says why.

The code gets the facts. A model, if you plug one in, makes the judgement: why this
customer is in this state, with the exact words it relied on. The engine then checks the
model's answer: it must be the right shape, and every quote must really appear in the
customer's messages. An answer that fails the check is thrown away and the word list's
answer is used instead, so the result never rests on something the model made up.

No model is needed. Without one, the word list below answers, as it always has.

Plug one in with environment settings (the key never goes in code or in the repo):
  CI_MODEL            anthropic | gemini | openai   (openai means any service that copies
                      OpenAI's format, including models you run yourself, e.g. Ollama)
  CI_MODEL_NAME       the model's name, e.g. claude-sonnet-5-5 or gemini-2.5-flash
  CI_MODEL_KEY        the key for that service (not needed for a model you run yourself)
  CI_MODEL_URL        only for openai: the service's address, e.g. http://localhost:11434/v1
  CI_MODEL_MAX        most customers to send to the model per run (default 20), to cap cost

Only customers already flagged at risk are sent, and only their own facts and messages.
Turning a model on sends those messages to the service you chose; that choice is yours.
"""
import json
import os
import re
import urllib.request
from collections import defaultdict
from datetime import timedelta

LOOKBACK_DAYS = 180
MAX_MESSAGES = 30
TIMEOUT_SECONDS = 60

INSTRUCTIONS = """You explain why a customer is in the state the facts show.
Use only the facts and messages given. Do not guess beyond them.
Reply with JSON only, no other text, in this shape:
{"reason": "one or two plain sentences on why", "quotes": ["text copied exactly from the messages"]}
Every quote must be copied word for word from one message, and be under 20 words.
If the messages don't show why, set reason to "Not clear from the evidence." and quotes to []."""


# ---------- the word list: the default answer, and the fallback ----------

def wordlist_reason(row, messages):
    """The answer without a model: the engine's own cause, and the leaving words if any."""
    quotes = []
    if row["status"] == "sudden break":
        from .experience import ENDING_PHRASES
        for m in messages:
            low = m["text"].lower()
            hit = next((p for p in ENDING_PHRASES if p in low), None)
            if hit:
                quotes = [_sentence_with(m["text"], hit)]
                break
    return {"reason": row["cause"][0].upper() + row["cause"][1:] + ".", "quotes": quotes, "by": "word list"}


def _sentence_with(text, phrase):
    for s in re.split(r"(?<=[.!?])\s+", text):
        if phrase in s.lower():
            return s.strip()
    return text.strip()


# ---------- the check every model answer must pass ----------

def _norm(s):
    return re.sub(r"\s+", " ", s.strip().strip('"').strip()).lower()


def check(answer, messages):
    """Return (ok, problem). Right shape, and every quote really appears in the messages."""
    if not isinstance(answer, dict):
        return False, "not a JSON object"
    reason, quotes = answer.get("reason"), answer.get("quotes")
    if not isinstance(reason, str) or not reason.strip():
        return False, "no reason given"
    if not isinstance(quotes, list) or not all(isinstance(q, str) for q in quotes):
        return False, "quotes are not a list of text"
    joined = " \n ".join(_norm(m["text"]) for m in messages)
    for q in quotes:
        if not q.strip() or _norm(q) not in joined:
            return False, f"quote not found in the messages: {q[:60]!r}"
    if quotes == [] and "not clear" not in reason.lower():
        return False, "a reason with no quotes to back it"
    return True, ""


def _parse(text):
    text = text.strip()
    m = re.search(r"\{.*\}", text, re.S)
    return json.loads(m.group(0) if m else text)


# ---------- the services ----------

class ModelRefused(Exception):
    """The model's service said no. Carries its status and its own message (never the key)."""


def _post(url, body, headers):
    import urllib.error
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"content-type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as err:
        try:
            detail = json.loads(err.read()).get("error", {})
            detail = detail.get("message", "") if isinstance(detail, dict) else str(detail)
        except Exception:
            detail = ""
        raise ModelRefused(f"HTTP {err.code}{': ' + detail[:200] if detail else ''}") from None


def _ask_anthropic(name, key, prompt, system=INSTRUCTIONS):
    out = _post("https://api.anthropic.com/v1/messages",
                {"model": name, "max_tokens": 4000, "system": system,
                 "messages": [{"role": "user", "content": prompt}]},
                {"x-api-key": key, "anthropic-version": "2023-06-01"})
    return "".join(b.get("text", "") for b in out.get("content", []))


def _ask_gemini(name, key, prompt, system=INSTRUCTIONS):
    out = _post(f"https://generativelanguage.googleapis.com/v1beta/models/{name}:generateContent",
                {"systemInstruction": {"parts": [{"text": system}]},
                 "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                 "generationConfig": {"responseMimeType": "application/json"}},
                {"x-goog-api-key": key})
    return "".join(p.get("text", "") for p in out["candidates"][0]["content"]["parts"])


def _ask_openai(name, key, prompt, url, system=INSTRUCTIONS):
    headers = {"authorization": f"Bearer {key}"} if key else {}
    out = _post(url.rstrip("/") + "/chat/completions",
                {"model": name, "messages": [{"role": "system", "content": system},
                                             {"role": "user", "content": prompt}]},
                headers)
    return out["choices"][0]["message"]["content"]


def model_from_env(env=None):
    """The plugged-in model as a function (prompt, system=...) -> text, or None when there is no model.
    `system` is the standing instruction: why-explaining by default, the brain's for decisions."""
    env = os.environ if env is None else env
    kind, name, key = env.get("CI_MODEL", "").lower(), env.get("CI_MODEL_NAME", ""), env.get("CI_MODEL_KEY", "")
    if not kind or kind == "wordlist":
        return None
    if not name:
        raise ValueError("CI_MODEL is set but CI_MODEL_NAME is not")
    if kind == "anthropic":
        ask = lambda p, system=INSTRUCTIONS: _ask_anthropic(name, key, p, system)
    elif kind == "gemini":
        ask = lambda p, system=INSTRUCTIONS: _ask_gemini(name, key, p, system)
    elif kind == "openai":
        url = env.get("CI_MODEL_URL") or "https://api.openai.com/v1"
        ask = lambda p, system=INSTRUCTIONS: _ask_openai(name, key, p, url, system)
    else:
        raise ValueError(f"unknown CI_MODEL {kind!r}: use anthropic, gemini, openai or leave it empty")
    ask.label = f"{kind}:{name}"
    return ask


# ---------- putting it together ----------

def messages_for(data, basket, account_id, as_of):
    """The customer's own messages, and those of contacts at that company, newest last."""
    ids = {account_id} | {a for a, b in basket.items() if b.account.company_id == account_id}
    since = as_of - timedelta(days=LOOKBACK_DAYS)
    msgs = [e for e in data.events if e.account_id in ids and e.kind == "conversation"
            and (e.text or "").strip() and since <= e.time <= as_of]
    msgs.sort(key=lambda e: e.time)
    return [{"date": e.time.date().isoformat(), "reply_hours": e.reply_hours, "text": e.text}
            for e in msgs[-MAX_MESSAGES:]]


def _prompt(row, messages):
    facts = {k: row[k] for k in ("name", "type", "status", "experience_score", "groups",
                                 "annual_value_gbp", "share_of_target")}
    return ("Facts (worked out by code, exact):\n" + json.dumps(facts, indent=1) +
            "\n\nMessages (oldest first):\n" + json.dumps(messages, indent=1) +
            f"\n\nWhy is this customer a {row['status']}?")


def explain(data, basket, at_risk, as_of, ask=None, limit=None):
    """Add a 'why' to each at-risk customer. Uses the model if given, else the word list."""
    limit = int(os.environ.get("CI_MODEL_MAX", 20)) if limit is None else limit
    stats = defaultdict(int)
    for i, row in enumerate(at_risk):
        msgs = messages_for(data, basket, row["account_id"], as_of)
        fallback = wordlist_reason(row, msgs)
        if ask is None or i >= limit:
            row["why"] = fallback
            stats["word list"] += 1
            continue
        try:
            answer = _parse(ask(_prompt(row, msgs)))
            ok, problem = check(answer, msgs)
        except Exception as err:  # the service failed or replied with something unreadable
            ok, problem = False, f"model call failed: {err}" if isinstance(err, ModelRefused) else \
                f"model call failed: {type(err).__name__}"
        if ok:
            row["why"] = {"reason": answer["reason"].strip(), "quotes": answer["quotes"],
                          "by": getattr(ask, "label", "model")}
            stats["model"] += 1
        else:
            row["why"] = {**fallback, "model_rejected": problem}
            stats["model answer rejected"] += 1
    return dict(stats)
