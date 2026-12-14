"""Actions out: deliver the engine's message to a channel people already use.

The engine has no interface of its own. Each sender takes the same result and
delivers it somewhere. Companies that want their own view build it from the
JSON output instead.

Two senders:
  email    any provider that offers SMTP (Gmail, Outlook, Fastmail...):
           CI_SMTP_HOST, CI_SMTP_PORT (default 587), CI_SMTP_USER, CI_SMTP_PASSWORD,
           CI_EMAIL_FROM (default CI_SMTP_USER), CI_EMAIL_TO (comma-separated)
  webhook  posts the result as JSON to any address that accepts it (your CRM, a WhatsApp or SMS
           gateway, Slack, Teams, an automation tool): CI_WEBHOOK_URL, and optionally
           CI_WEBHOOK_SECRET, used to sign each post (header X-CI-Signature: sha256 of the body)
Settings come from environment variables, so no password lives in the code.

Sudden breaks go out as an alert at once (run with --mode alerts, daily); everything else goes
in the weekly message (--mode weekly). Alerts already sent are remembered, so each goes once.
"""
import hashlib
import hmac
import json
import os
import smtplib
import urllib.request
from email.message import EmailMessage
from pathlib import Path


def subject_for(result):
    t = result["target"]
    leaving = result["standing"].get("recurring_leaving", [])
    alert = "ALERT: a client is leaving. " if leaving else ""
    return f"{alert}£{t['target_gbp']:,.0f} target for {t['period']}: {result['verdict']}"


def send_email(result, body, env=os.environ, subject=None):
    host = env.get("CI_SMTP_HOST")
    to = [a.strip() for a in env.get("CI_EMAIL_TO", "").split(",") if a.strip()]
    if not host or not to:
        raise SystemExit("Email not sent: set CI_SMTP_HOST and CI_EMAIL_TO (see ci_engine/senders.py).")
    msg = EmailMessage()
    msg["Subject"] = subject or subject_for(result)
    msg["From"] = env.get("CI_EMAIL_FROM") or env.get("CI_SMTP_USER", "")
    msg["To"] = ", ".join(to)
    msg.set_content(body + "\n\n-- \nSent by the commercial intelligence engine. "
                    "Full result attached as JSON for your own tools.")
    import json
    msg.add_attachment(json.dumps(result, indent=2, default=str).encode(), maintype="application",
                       subtype="json", filename="result.json")
    port = int(env.get("CI_SMTP_PORT", "587"))
    with smtplib.SMTP(host, port, timeout=30) as s:
        if env.get("CI_SMTP_STARTTLS", "1") != "0":
            s.starttls()
        if env.get("CI_SMTP_USER"):
            s.login(env["CI_SMTP_USER"], env.get("CI_SMTP_PASSWORD", ""))
        s.send_message(msg)
    return to


def send_webhook(payload, env=os.environ):
    url = env.get("CI_WEBHOOK_URL")
    if not url:
        raise SystemExit("Webhook not sent: set CI_WEBHOOK_URL (see ci_engine/senders.py).")
    body = json.dumps(payload, default=str).encode()
    headers = {"content-type": "application/json"}
    if env.get("CI_WEBHOOK_SECRET"):
        headers["X-CI-Signature"] = hmac.new(env["CI_WEBHOOK_SECRET"].encode(), body, hashlib.sha256).hexdigest()
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status


def new_alerts(out, state_dir):
    """Sudden breaks not alerted before. Remembers what it returns in state_dir/alerted.json."""
    breaks = [r for r in out["_readings"].values()
              if (r.get("experience") or {}).get("status") == "sudden break"]
    path = Path(state_dir) / "alerted.json" if state_dir else None
    sent = set(json.loads(path.read_text())) if path and path.exists() else set()
    fresh = [r for r in breaks if r["account_id"] not in sent]
    if path and fresh:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(sorted(sent | {r["account_id"] for r in fresh})))
    return fresh


def alert_text(fresh, gbp):
    lines = []
    for r in fresh:
        x = r["experience"]
        lines.append(f"{r['name']}: {x['cause']}. Worth {gbp(r['amount_gbp'])} a year; "
                     f"{gbp(x['revenue_at_risk_gbp'] or 0)} at risk. Respond this week: find the cause, don't discount.")
    return "\n".join(lines)
