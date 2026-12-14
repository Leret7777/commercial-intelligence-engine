"""Tell the engine what happened to one of its recommendations, for what the data can't show.

  python3 -m ci_engine.tell --learn <folder>                      list open recommendations
  python3 -m ci_engine.tell --learn <folder> <id> --done yes --worked no --note "they said no: budget"

A no is evidence: it teaches the engine as much as a yes. The live service has the same thing
as the record_outcome action.
"""
import argparse
import os
from datetime import datetime

from .learning import Record


def yes_no(v):
    if v is None:
        return None
    return v.strip().lower() in ("yes", "y", "true", "1")


def main():
    ap = argparse.ArgumentParser(description="Say what happened to a recommendation")
    ap.add_argument("id", nargs="?", help="the recommendation's id (leave out to list open ones)")
    ap.add_argument("--learn", default=os.environ.get("CI_LEARN"), help="the learning record folder")
    ap.add_argument("--done", help="yes or no: did you do it?")
    ap.add_argument("--worked", help="yes or no: did it work? Leave out if it's too early to say")
    ap.add_argument("--note", default="", help="what happened, in a few words")
    a = ap.parse_args()
    if not a.learn:
        ap.error("--learn is required (or set CI_LEARN)")
    rec = Record(a.learn)
    if not a.id:
        for r in rec.open(datetime.now()):
            print(f"{r['id']}  {r['kind'].replace('_', ' ')}  {r.get('subject') or r.get('route') or ''}  "
                  f"(check after {r['check_after'][:10]})  {r['why'][:90]}")
        return
    if a.done is None:
        ap.error("--done yes or --done no is required")
    row = rec.told(a.id, yes_no(a.done), yes_no(a.worked), a.note)
    print(f"Recorded: {a.id} done={row['done']} worked={row['worked']}")


if __name__ == "__main__":
    main()
