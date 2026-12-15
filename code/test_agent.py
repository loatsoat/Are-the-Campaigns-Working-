"""Self-checks for the agent slice: schema validation, fallback and row shape.

No API key and no model call: the pieces under test are the ones that run after
the model has answered, which is where a bad response has to be caught.
"""
import json
import sys

import agent

GOOD = {"allocations": [{"ad_variant_id": "ad_09", "scope_id": "scope_1", "amount_usd": 125.0, "status": "funded"}],
        "unallocated_budget_usd": 0.0, "decision_metrics": [], "creative_recommendations": [],
        "comparisons": [], "evidence_refs": [], "rationale": "Funded ad_09 on the settled report."}


def test_accepts_a_well_formed_plan() -> None:
    assert agent.validate(GOOD) == []


def test_rejects_each_way_a_plan_can_be_wrong() -> None:
    cases = {
        "status": {**GOOD, "allocations": [{**GOOD["allocations"][0], "status": "approved"}]},
        "amount_usd": {**GOOD, "allocations": [{**GOOD["allocations"][0], "amount_usd": "125"}]},
        "rationale": {**GOOD, "rationale": "   "},
        "unallocated_budget_usd": {**GOOD, "unallocated_budget_usd": None},
        "evidence_refs": {**GOOD, "evidence_refs": {}},
    }
    for field, plan in cases.items():
        bad = agent.validate(plan)
        assert bad, "%s: a broken plan passed validation" % field
        assert any(field in b for b in bad), "%s: rejected, but not for that field: %s" % (field, bad)
    assert agent.validate([]) and agent.validate("{}")


def test_fallback_funds_nothing_and_says_why() -> None:
    p = agent.unallocated_plan(125.0, "no schema-valid plan")
    assert agent.validate(p) == [] and p["allocations"] == [] and p["unallocated_budget_usd"] == 125.0


def test_row_matches_the_published_header() -> None:
    row = agent.to_row("case_36", GOOD)
    assert len(row) == len(agent.HEADER)
    assert row[0] == "case_36" and row[2] == "0.00"
    assert json.loads(row[1])[0]["ad_variant_id"] == "ad_09"
    assert row[-1] == GOOD["rationale"]


if __name__ == "__main__":
    for name, fn in sorted(vars().copy().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
    print("agent self-checks: ALL PASS")
