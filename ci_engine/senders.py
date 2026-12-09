"""Actions out: deliver the engine's message to a channel people already use.

The engine has no interface of its own. Each sender takes the same result and
delivers it somewhere. Companies that want their own view build it from the
JSON output instead.

Email works with any provider that offers SMTP (Gmail, Outlook, Fastmail...).
Settings come from environment variables, so no password lives in the code:
  CI_SMTP_HOST, CI_SMTP_PORT (default 587), CI_SMTP_USER, CI_SMTP_PASSWORD,
  CI_EMAIL_FROM (default CI_SMTP_USER), CI_EMAIL_TO (comma-separated)
"""
import os
import smtplib
from email.message import EmailMessage


def subject_for(result):
    t = result["target"]
    leaving = result["standing"].get("recurring_leaving", [])
    alert = "ALERT: a client is leaving. " if leaving else ""
    return f"{alert}£{t['target_gbp']:,.0f} target for {t['period']}: {result['verdict']}"


def send_email(result, body, env=os.environ):
    host = env.get("CI_SMTP_HOST")
    to = [a.strip() for a in env.get("CI_EMAIL_TO", "").split(",") if a.strip()]
    if not host or not to:
        raise SystemExit("Email not sent: set CI_SMTP_HOST and CI_EMAIL_TO (see ci_engine/senders.py).")
    msg = EmailMessage()
    msg["Subject"] = subject_for(result)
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
