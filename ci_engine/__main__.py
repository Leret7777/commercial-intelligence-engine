"""Run the engine.

  python3 -m ci_engine --data synthetic/data --source sources/synthetic_csv.json
  add --json to print the full result for machines
  add --out runs/ to keep a copy of every run (the history the engine learns from later)
  add --learn <private folder> to keep the learning record between runs
  add --send email,webhook to deliver the message (settings in ci_engine/senders.py)
  add --mode alerts to send only new sudden breaks, at once (run it daily)
  set CI_MODEL and its settings to plug in the brain (see ci_engine/reader.py); without one,
  the run gives the findings without decisions, and your own agent can decide through MCP
"""
import argparse
import json
import os
from datetime import datetime
from pathlib import Path

from .normalise import load
from .reader import model_from_env
from .reality import action_text, gbp
from .senders import alert_text, new_alerts, send_email, send_webhook
from .think import brain_actions_text, think


def main():
    ap = argparse.ArgumentParser(description="Commercial intelligence engine")
    ap.add_argument("--data", default=os.environ.get("CI_DATA"), help="folder holding the source's files")
    ap.add_argument("--source", default=os.environ.get("CI_SOURCE"), help="mapping file for that source")
    ap.add_argument("--json", action="store_true", help="print the full result as JSON, for machines")
    ap.add_argument("--as-of", default=os.environ.get("CI_AS_OF"),
                    help="date to judge from, YYYY-MM-DD (default: today)")
    ap.add_argument("--out", default=os.environ.get("CI_OUT"), help="folder to save each run's result in")
    ap.add_argument("--learn", default=os.environ.get("CI_LEARN"),
                    help="private folder for the learning record (recommendations, results, weights)")
    ap.add_argument("--mode", default=os.environ.get("CI_MODE", "weekly"), choices=["weekly", "alerts"],
                    help="weekly: the full message; alerts: only new sudden breaks, sent at once")
    ap.add_argument("--send", default=os.environ.get("CI_SEND", ""),
                    help="where to deliver: email, webhook, or both (email,webhook)")
    a = ap.parse_args()
    if not a.data or not a.source:
        ap.error("--data and --source are required (or set CI_DATA and CI_SOURCE)")

    as_of = datetime.fromisoformat(a.as_of + "T23:59:59") if a.as_of else None
    ask = model_from_env()
    out = think(load(a.data, a.source), as_of, ask=ask, learn_dir=a.learn,
                record=(a.mode == "weekly"))
    machine = {k: v for k, v in out.items() if not k.startswith("_")}
    sends = [x.strip() for x in a.send.split(",") if x.strip()]

    if a.mode == "alerts":
        fresh = new_alerts(out, a.learn or a.out)
        if not fresh:
            print("No new sudden breaks.")
            return
        text = alert_text(fresh, gbp)
        print(text)
        if "email" in sends:
            send_email(out["result"], text, subject=f"ALERT: {', '.join(r['name'] for r in fresh)}")
        if "webhook" in sends:
            send_webhook({"kind": "alert", "accounts": fresh})
        return

    # actions first; where the business stands is the reason for them, so it comes second
    text = "\n".join(brain_actions_text(out, gbp)) + "\n\nWhere you stand:\n" + action_text(out["result"])
    print(json.dumps(machine, indent=2, default=str) if a.json else text)
    if a.out:
        folder = Path(a.out)
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%dT%H%M%S")
        (folder / f"run-{stamp}.json").write_text(json.dumps(machine, indent=2, default=str))
    if "email" in sends:
        to = send_email(machine, text)
        print(f"\nEmailed to {', '.join(to)}")
    if "webhook" in sends:
        send_webhook({"kind": "weekly", **machine})
        print("\nPosted to the webhook")


if __name__ == "__main__":
    main()
