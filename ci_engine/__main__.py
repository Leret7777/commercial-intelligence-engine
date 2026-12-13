"""Run the engine.

  python3 -m ci_engine --data synthetic/data --source sources/synthetic_csv.json
  add --json to print the full result for machines
  add --out runs/ to keep a copy of every run (the history the engine learns from later)
  add --send email to deliver the message (settings in ci_engine/senders.py)
  set CI_MODEL and its settings to let a model explain why (see ci_engine/reader.py)
"""
import argparse
import json
import os
from datetime import datetime
from pathlib import Path

from .normalise import load
from .reader import model_from_env
from .reality import action_text, run


def main():
    ap = argparse.ArgumentParser(description="Commercial intelligence engine: reality check")
    ap.add_argument("--data", default=os.environ.get("CI_DATA"), help="folder holding the source's files")
    ap.add_argument("--source", default=os.environ.get("CI_SOURCE"), help="mapping file for that source")
    ap.add_argument("--json", action="store_true", help="print the full result as JSON, for machines")
    ap.add_argument("--as-of", default=os.environ.get("CI_AS_OF"),
                    help="date to judge from, YYYY-MM-DD (default: today)")
    ap.add_argument("--out", default=os.environ.get("CI_OUT"), help="folder to save each run's result in")
    ap.add_argument("--send", default=os.environ.get("CI_SEND"), choices=["email"],
                    help="deliver the message")
    a = ap.parse_args()
    if not a.data or not a.source:
        ap.error("--data and --source are required (or set CI_DATA and CI_SOURCE)")

    as_of = datetime.fromisoformat(a.as_of + "T23:59:59") if a.as_of else None
    result, _ = run(load(a.data, a.source), as_of, ask=model_from_env())
    text = action_text(result)
    print(json.dumps(result, indent=2, default=str) if a.json else text)

    if a.out:
        out = Path(a.out)
        out.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%dT%H%M%S")
        (out / f"run-{stamp}.json").write_text(json.dumps(result, indent=2, default=str))
    if a.send == "email":
        from .senders import send_email
        to = send_email(result, text)
        print(f"\nEmailed to {', '.join(to)}")


if __name__ == "__main__":
    main()
