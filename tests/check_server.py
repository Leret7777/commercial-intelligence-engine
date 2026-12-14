"""Check the live service's actions without a network: python3 tests/check_server.py
Needs the packages in requirements.txt."""
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
TMP = tempfile.mkdtemp()
os.environ.update(CI_DATA=str(ROOT / "synthetic/data"), CI_SOURCE=str(ROOT / "sources/synthetic_csv.json"),
                  CI_AS_OF="2026-12-08", CI_LEARN=f"{TMP}/learning", CI_USAGE=f"{TMP}/usage/usage.jsonl")

from mcp.client.client import Client  # noqa: E402
from ci_engine.server import server  # noqa: E402

from stand_in_brain import stand_in  # noqa: E402

EXPECTED = {"run_reality_check", "judge_ambition", "plan_routes", "data_quality", "get_basket", "get_account",
            "get_experience", "get_brain_context", "submit_actions", "record_outcome", "get_learning",
            "get_gaps", "get_accounts", "get_relevance", "get_usage"}


def read(r):
    return r.structured_content if getattr(r, "structured_content", None) else json.loads(r.content[0].text)


async def main():
    checks = []
    async with Client(server) as c:
        names = {t.name for t in (await c.list_tools()).tools}
        checks.append(("all fifteen actions offered", names == EXPECTED))
        rc = read(await c.call_tool("run_reality_check", {}))
        checks.append(("reality check verdict", rc["result"]["verdict"] == "too ambitious on current evidence"))
        checks.append(("message mentions the leaving client", "Ferro Dynamics" in rc["message"]))
        ja = read(await c.call_tool("judge_ambition", {}))
        checks.append(("gap matches the reality check", ja["gap_gbp"] == rc["result"]["plan"]["gap"]))
        gb = read(await c.call_tool("get_basket", {"stage": "customer", "limit": 5}))
        checks.append(("basket filters by stage", all(a["stage"] == "customer" for a in gb["accounts"])))
        bad = read(await c.call_tool("get_basket", {"stage": "nonsense"}))
        checks.append(("unknown stage refused", "error" in bad))
        ga = read(await c.call_tool("get_account", {"account_id": "acc_01144"}))
        checks.append(("C03 is primed to renew", "renew" in ga.get("primed_for", [])))
        ex = read(await c.call_tool("get_experience", {"status": "sudden break"}))
        checks.append(("experience finds the sudden break", [a["account_id"] for a in ex["accounts"]] == ["acc_01142"]))
        dq = read(await c.call_tool("data_quality", {}))
        checks.append(("duplicates reported", dq["data_cleaning"]["duplicates_merged"] == 11))

        # your own model as the brain: read the context, decide, hand the choices back
        bc = read(await c.call_tool("get_brain_context", {}))
        checks.append(("brain gets instructions and context", "brain" in bc["instructions"].lower()
                       and bc["context"]["target"]["gap_gbp"] == rc["result"]["plan"]["gap"]))
        prompt = "context: " + json.dumps(bc["context"], default=str)
        choices = json.loads(stand_in(prompt))["actions"]
        sa = read(await c.call_tool("submit_actions", {"actions": choices}))
        checks.append(("good choices accepted and priced", len(sa["accepted"]) >= 5
                       and all("value_gbp_a_year" in a for a in sa["accepted"])))
        checks.append(("bad choices refused with reasons", len(sa["rejected"]) == 3))
        rec_id = sa["accepted"][0]["id"]
        ro = read(await c.call_tool("record_outcome", {"recommendation_id": rec_id, "done": True, "worked": False,
                                                        "note": "they said no: budget frozen"}))
        checks.append(("an outcome can be recorded", ro.get("recorded", {}).get("worked") is False))
        gl = read(await c.call_tool("get_learning", {}))
        checks.append(("learning shows the result", any(j["rec_id"] == rec_id for j in gl["recent_results"])))
        gg = read(await c.call_tool("get_gaps", {}))
        checks.append(("gaps include a pattern", any(g["reason"] == "a pattern across the basket" for g in gg["gaps"])))
        gc = read(await c.call_tool("get_accounts", {"primed_for": "at risk"}))
        checks.append(("accounts filter by primed for", gc["matching"] > 0 and
                       all("at risk" in a["primed_for"] for a in gc["accounts"])))
        gr = read(await c.call_tool("get_relevance", {}))
        checks.append(("relevance over time", len(gr["relevance"]["over_time"]) == 6))
        gu = read(await c.call_tool("get_usage", {}))
        checks.append(("usage is counted, arguments are not", gu["by_tool"].get("submit_actions") == 1
                       and "budget frozen" not in Path(os.environ["CI_USAGE"]).read_text()))
    for name, ok in checks:
        print(("PASS " if ok else "FAIL ") + name)
    print(f"\n{sum(ok for _, ok in checks)} of {len(checks)} service checks passed")


asyncio.run(main())
