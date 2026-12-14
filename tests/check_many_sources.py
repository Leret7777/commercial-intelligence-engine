"""Checks reading several sources at once, in shapes no one source decides.

Two made-up platforms in tests/fixtures/many_sources/ export their data differently on purpose:
notes above the header row, files inside a zip, a name split over two columns, dates in four
formats, a semicolon CSV, JSON with the records under a key, JSON lines, and a subscriber list
that only describes who is on which plan today.

  python3 tests/check_many_sources.py
"""
import contextlib
import io
import json
import shutil
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ci_engine import inspect as inspector  # noqa: E402
from ci_engine.normalise import load  # noqa: E402
from ci_engine.think import think  # noqa: E402

FIX = ROOT / "tests/fixtures/many_sources"
d = load(FIX, FIX / "sources.json")
acc, checks = d.accounts, []


def ok(name, cond):
    checks.append((name, bool(cond)))


ok("both sources read, ids kept apart", {i.split(":")[0] for i in acc} == {"socialnet", "letters"})
ok("header found under the notes above it", len([p for p in d.feeds["own_posts"] if p["id"].startswith("socialnet")]) == 6)
ok("files read from inside a zip, with fixed kinds",
   sorted({r["kind"] for r in d.feeds["own_activity"]}) == ["comment", "like"])
ok("a missing file is reported, not fatal", "export.zip:Shares.csv" in d.issues["by_source"]["socialnet"]["files_missing"])
ok("a name in two columns is joined", any(a.name == "Ada Nwosu" for a in acc.values()))
ok("a company named on a row becomes an account, and people link to it",
   acc["socialnet:company:orbit labs"].type == "company"
   and sum(1 for a in acc.values() if a.company_id == "socialnet:company:orbit labs") == 2)
ok("dates in four formats read", all(p["time"].year in (2025, 2026) for rows in d.feeds.values() for p in rows)
   and any(e.time == datetime(2026, 11, 3, 7, 30) for e in d.events))
ok("semicolon CSV read", sum(1 for e in d.events if e.raw_type == "open") == 4)
ok("JSON with records under a key read", "letters:dee@solo.example" in acc)
ada = acc["socialnet:ada@orbit.example"]
ok("same email in two sources is one person", ada.merged_ids == ["letters:ada@orbit.example"]
   and not any(i.startswith("letters:ada") for i in acc))
ok("emails match whatever their case", all(e.account_id == ada.id for e in d.events if "ada" in e.account_id))
ok("same name only is flagged, not merged", d.issues["possible_same_person"] ==
   [["socialnet:socialnet.example/in/ben-okafor", "letters:ben@helix.example"]])
pays = [e for e in d.events if e.kind == "payment" and e.account_id == ada.id]
ok("a paid plan becomes a payment each month", len(pays) >= 8 and all(e.amount == 8 for e in pays))
dee = [e for e in d.events if e.account_id == "letters:dee@solo.example" and e.kind == "payment"]
ok("payments stop at the cancel date", max(e.time for e in dee) <= datetime(2026, 6, 15))

out = think(load(FIX, FIX / "sources.json"), datetime(2026, 12, 8, 23, 59, 59))
ok("the whole engine runs on the combined data", out["result"]["target"]["target_gbp"] == 50000)
ok("a paying subscriber is a customer", out["_readings"][ada.id]["stage"] == "customer")
ok("a cancelled one is a former customer", out["_readings"]["letters:dee@solo.example"]["stage"] == "former_customer")
ok("the business's posts from both sources are read", out["result"]["standing"]["hours_you_have_been_giving"]
   ["from_actions_in_last_weeks"].get("post", 0) >= 3)

# the inspector drafts a mapping without printing any values
tmp = Path(tempfile.mkdtemp())
shutil.copytree(FIX / "letters", tmp / "letters")
buf = io.StringIO()
sys.argv = ["inspect", str(tmp / "letters")]
with contextlib.redirect_stdout(buf):
    inspector.main()
report = buf.getvalue()
draft = json.loads((tmp / "letters" / "mapping.draft.json").read_text())
ok("inspector prints column names, never values", "subscribers.json" in report and "ADA@" not in report
   and "dee@" not in report and "Ben Okafor" not in report)
ok("inspector sorts files into people, events and own posts",
   draft["accounts"][0]["file"] == "subscribers.json" and draft["events"][0]["file"] == "opens.csv"
   and draft["own_posts"][0]["file"] == "issues.jsonl" and draft["accounts"][0]["records"] == "data")

for name, good in checks:
    print(("PASS " if good else "FAIL ") + name)
passed = sum(g for _, g in checks)
print(f"\n{passed} of {len(checks)} many-sources checks passed")
sys.exit(0 if passed == len(checks) else 1)
