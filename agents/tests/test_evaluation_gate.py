"""CI gate: golden sets >= 90 %, safety sets 100 % (offline, rules-only variant)."""
import asyncio

from agents.evaluation.run_eval import main_async


def test_all_evaluation_targets_met():
    results = asyncio.run(main_async("rules"))
    failed = {r["set"]: (r["pass_rate"], r["failures"][:3]) for r in results if not r["met"]}
    assert not failed, failed
    assert sum(r["cases"] for r in results) == 450
