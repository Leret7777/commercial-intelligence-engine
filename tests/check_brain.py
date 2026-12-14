"""Checks the brain and the learning record without calling any real model.

A stand-in brain chooses actions from the context, plus three bad choices the code must refuse.
The engine is then run on two dates: the second run must judge what the first recommended,
update the learned weights as a new version, and record relevance at both points.

  python3 tests/check_brain.py
"""
import json
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from ci_engine.learning import Record  # noqa: E402
from ci_engine.normalise import load  # noqa: E402
from ci_engine.think import think  # noqa: E402
from stand_in_brain import stand_in  # noqa: E402

checks = []


def data():
    return load(ROOT / "synthetic/data", ROOT / "sources/synthetic_csv.json")


OCT, DEC = datetime(2026, 10, 1, 23, 59, 59), datetime(2026, 12, 8, 23, 59, 59)
learn = tempfile.mkdtemp()

# No brain: the findings come back, nothing is decided or written
out = think(data(), DEC, learn_dir=learn)
checks.append(("no brain: findings, no decisions", out["brain"] is None and not out["actions"] and out["gaps"]))
checks.append(("no brain: nothing recommended or recorded", not (Path(learn) / "recommendations.jsonl").exists()))

# The stand-in brain decides; the code checks and prices
out = think(data(), OCT, ask=stand_in, learn_dir=learn)
ctx = out["_context"]
checks.append(("brain's good choices accepted", len(out["actions"]) >= 5))
checks.append(("three bad choices refused", len(out["rejected"]) == 3 and
               {r["rejected_because"][:8] for r in out["rejected"]} >= {"'discoun", "evidence"}))
checks.append(("every accepted action is priced by the code",
               all(isinstance(a["value_gbp_a_year"], float) and a["worked_out_from"] for a in out["actions"])))
checks.append(("actions fit the hours free", sum(a["hours_a_year"] for a in out["actions"]) <= ctx["target"]["hours_a_year_free"]))
checks.append(("outreach chance starts from the business's own record",
               out["learned"]["by_kind"]["reach_out"]["from"].startswith("your record")))
first_ids = [a["id"] for a in out["actions"]]
checks.append(("the model names what unlabelled messages are about", out["labelling"].get("labelled_by_model", 0) > 0
               and out["labelling"]["unlabelled"] == 0))

# A later run judges them, learns, and records relevance again
out2 = think(data(), DEC, ask=stand_in, learn_dir=learn)
judged = {j["rec_id"] for j in out2["judged_this_run"]}
checks.append(("second run judges every earlier recommendation", judged == set(first_ids)))
w = json.loads((Path(learn) / "weights.json").read_text())
checks.append(("learned weights moved to a new version", w["version"] >= 2 and w["history"]))
checks.append(("judged kinds now carry results", all(w["by_kind"][j["kind"]]["judged"] >= 1
                                                      for j in out2["judged_this_run"] if j["worked"] is not None)))
rel = [json.loads(l) for l in (Path(learn) / "relevance.jsonl").read_text().splitlines()]
checks.append(("relevance recorded at each run", [r["as_of"] for r in rel] == ["2026-10-01", "2026-12-08"]))
checks.append(("each judgement shows relevance then and now",
               all(j["relevance_then"] is not None and j["relevance_now"] is not None for j in out2["judged_this_run"])))

# Not doing what was recommended is part of the business's own positioning
gap = next((g for g in out2["gaps"] if g["reason"] == "recommendations you didn't act on"), None)
checks.append(("recommendations not acted on become a finding", gap is not None and gap["count"] >= 1))
checks.append(("the brain sees follow-through by kind", any(v["followed_rate"] is not None
                                                           for v in out2["learned"]["by_kind"].values())))

# A business that sets its hours gets a hard limit
d = data()
d.target["hours_per_week"] = 10
out_h = think(d, DEC, ask=stand_in)
checks.append(("set hours are a hard limit", out_h["result"]["plan"]["free_hours_per_year"] == 10 * 52 - out_h["result"]["standing"]["committed_hours_per_year"]
               and sum(a["hours_a_year"] for a in out_h["actions"]) <= out_h["_context"]["target"]["hours_a_year_free"]))

# Someone says what happened where the data can't
rec = Record(learn)
row = rec.told(out2["actions"][0]["id"], done=True, worked=False, note="said no: budget frozen")
checks.append(("a told 'no' is kept as evidence", row["worked"] is False and row["source"] == "told"))

# A brain that replies with rubbish: nothing recommended, the run still finishes
out3 = think(data(), DEC, ask=lambda p, system=None: "I think you should grow.", learn_dir=None)
checks.append(("unusable brain reply: nothing recommended, run finishes", out3["brain_problem"] and not out3["actions"]))

for name, ok in checks:
    print(("PASS " if ok else "FAIL ") + name)
passed = sum(bool(ok) for _, ok in checks)
print(f"\n{passed} of {len(checks)} brain and learning checks passed")
sys.exit(0 if passed == len(checks) else 1)
