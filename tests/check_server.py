"""Check the live service's actions without a network: python3 tests/check_server.py
Needs the packages in requirements.txt."""
import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.update(CI_DATA=str(ROOT / "synthetic/data"), CI_SOURCE=str(ROOT / "sources/synthetic_csv.json"),
                  CI_AS_OF="2026-12-08")

from mcp.client.client import Client  # noqa: E402
from ci_engine.server import server  # noqa: E402

EXPECTED = {"run_reality_check", "judge_ambition", "plan_routes", "data_quality", "get_basket", "get_account",
            "get_experience"}


def read(r):
    return r.structured_content if getattr(r, "structured_content", None) else json.loads(r.content[0].text)


async def main():
    checks = []
    async with Client(server) as c:
        names = {t.name for t in (await c.list_tools()).tools}
        checks.append(("all seven actions offered", names == EXPECTED))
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
        checks.append(("C03 is a pause", ga.get("after_cancel") == "pause"))
        ex = read(await c.call_tool("get_experience", {"status": "sudden break"}))
        checks.append(("experience finds the sudden break", [a["account_id"] for a in ex["accounts"]] == ["acc_01142"]))
        dq = read(await c.call_tool("data_quality", {}))
        checks.append(("duplicates reported", dq["data_cleaning"]["duplicates_merged"] == 11))
    for name, ok in checks:
        print(("PASS " if ok else "FAIL ") + name)
    print(f"\n{sum(ok for _, ok in checks)} of {len(checks)} service checks passed")


asyncio.run(main())
