"""Self-checks for the agent slice: schema validation, fallback and row shape.

No API key and no model call: the pieces under test are the ones that run after
the model has answered, which is where a bad response has to be caught.
"""
import json
import logging
import os
import sys
import tempfile

import agent
import tools

GOOD = {"allocations": [{"ad_variant_id": "ad_09", "scope": {"scope_id": "scope_1"}, "allocation_usd": 125.0}],
        "unallocated_budget_usd": 0.0,
        "decision_metrics": [{"ad_variant_id": "ad_09", "scope": {"scope_id": "scope_1"},
                              "primary": {"name": "net_value", "value": 4819.36, "unit": "USD", "status": "confirmed"},
                              "secondary": {"name": "late_rate", "value": 3.61, "unit": "percent",
                                            "status": "confirmed", "operator": "<=", "limit": 6,
                                            "meets_limit": True}}],
        "creative_recommendations": [], "comparisons": [], "evidence_refs": [],
        "rationale": "Funded $125 to ad_09 in scope_1 on the settled report: net_value $4819.36, late_rate 3.61% against a 6% limit."}


def test_accepts_a_well_formed_plan() -> None:
    assert agent.validate(GOOD) == []


def test_the_schema_file_and_the_validator_agree_on_the_shape() -> None:
    """Both are written from dataset/output_json.md; neither may drift from it."""
    with open(os.path.join(os.path.dirname(os.path.abspath(agent.__file__)),
                           "prompts", "output_schema.json"), encoding="utf-8") as fh:
        schema = json.load(fh)
    alloc = schema["properties"]["allocations"]["items"]
    assert set(alloc["required"]) == {"ad_variant_id", "scope", "allocation_usd"}, alloc["required"]
    assert "status" not in alloc["properties"], "allocations must carry no status"
    assert set(schema["$defs"]["metric_status"]["enum"]) == agent.METRIC_STATUSES
    assert set(schema["required"]) == {"rationale", "unallocated_budget_usd", *agent.JSON_COLUMNS}


def test_rejects_each_way_a_plan_can_be_wrong() -> None:
    metric = GOOD["decision_metrics"][0]
    cases = {
        "allocation_usd": {**GOOD, "allocations": [{**GOOD["allocations"][0], "allocation_usd": "125"}]},
        "scope": {**GOOD, "allocations": [{"ad_variant_id": "ad_09", "scope_id": "scope_1",
                                           "allocation_usd": 125.0}]},
        "contract does not have": {**GOOD, "allocations": [{**GOOD["allocations"][0], "status": "funded"}]},
        "rationale": {**GOOD, "rationale": "   "},
        "unallocated_budget_usd": {**GOOD, "unallocated_budget_usd": None},
        "evidence_refs": {**GOOD, "evidence_refs": {}},
        "primary.status": {**GOOD, "decision_metrics": [{**metric,
                           "primary": {**metric["primary"], "status": "settled"}}]},
        "meets_limit": {**GOOD, "decision_metrics": [{**metric,
                        "secondary": {**metric["secondary"], "meets_limit": "yes"}}]},
        "varied": {**GOOD, "comparisons": [{"status": "proposed", "comparison_id": None,
                   "arms": ["a", "b"], "varied": ["opening", "cta"], "held_fixed": [],
                   "decision_rule": "switch if cheaper"}]},
        "no finding": {**GOOD, "comparisons": [{"status": "analyzed", "comparison_id": "ab-test_01",
                       "arms": ["arm_01", "arm_02"], "varied": ["video"], "held_fixed": []}]},
        "claims funding": {**GOOD, "allocations": [],
                           "rationale": "Funding follows the goal: $125 to ad_09 in scope_1 at the cutoff."},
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
    assert row[0] == "case_36" and row[2] == "0", row[2]  # main.py writes a plain number
    assert agent.money(12.5) == "12.50" and agent.money(125.0) == "125"
    assert json.loads(row[1])[0]["allocation_usd"] == 125.0
    assert row[-1] == GOOD["rationale"]


def test_every_published_tool_is_implemented_and_reaches_the_model() -> None:
    """tools.json is a scored artifact only if the model actually receives it."""
    implemented = {t.name for t in agent.REGISTRY}
    assert implemented == set(agent.TOOL_SPECS), implemented ^ set(agent.TOOL_SPECS)
    for tool in agent.REGISTRY:
        spec, sent = agent.TOOL_SPECS[tool.name], tool.to_dict()
        assert sent["description"].startswith(spec["description"][:60]), tool.name
        assert "Do not" in sent["description"], "%s: no when-not-to-use guidance" % tool.name
        assert set(sent["input_schema"]["properties"]) == set(spec["input_schema"]["properties"]), tool.name
        for name, prop in sent["input_schema"]["properties"].items():
            assert prop.get("description"), "%s.%s: argument reaches the model undocumented" % (tool.name, name)


def test_every_tool_runs_against_the_real_dataset() -> None:
    """A constraint the prompt states must have a tool that can check it."""
    scopes = json.loads(agent.get_case_scopes("case_36"))
    scope_ids = [s["scope_id"] for s in scopes]
    dels = json.loads(agent.query_deliveries(scope_ids, "2026-12-16"))
    ids = [d["delivery_id"] for d in dels]
    assert scopes and dels, "case_36 returned no scopes or no deliveries"
    for name, out in [
        ("get_campaign_brief", agent.get_campaign_brief("campaign_02")),
        ("query_outcomes", agent.query_outcomes(ids, "net_fulfilled_featured_apple_unit", "2026-12-16")),
        ("query_secondary", agent.query_secondary(ids, "late_gift_fulfillment_rate", "2026-12-16")),
        ("query_spend_caps", agent.query_spend_caps(scope_ids, "2026-12-16")),
        ("get_ad_creative", agent.get_ad_creative("campaign_02")),
        ("get_video_segments", agent.get_video_segments(ids, "2026-12-16")),
        ("get_comparisons", agent.get_comparisons(ids, "2026-12-16")),
    ]:
        parsed = json.loads(out)  # every tool returns the model parseable JSON, empty or not
        assert parsed is not None, "%s returned null, not data or an empty result" % name
        print("   %-20s -> %d chars" % (name, len(out)))


def test_the_cutoff_guard_supersedes_and_hides() -> None:
    rows = [{"delivery_id": "d1", "report_id": "r1", "event": "e", "reported_on": "2026-12-01", "settles_on": None},
            {"delivery_id": "d1", "report_id": "r2", "event": "e", "reported_on": "2026-12-10", "settles_on": None},
            {"delivery_id": "d2", "report_id": "r3", "event": "e", "reported_on": "2026-12-20", "settles_on": None},
            {"delivery_id": "d3", "report_id": "r4", "event": "other", "reported_on": "2026-12-01", "settles_on": None},
            {"delivery_id": "d4", "report_id": "r5", "event": "e", "reported_on": "2026-12-01", "settles_on": "2026-12-30"}]
    kept = agent.latest_visible(rows, "event", "e", "2026-12-15")
    assert [r["report_id"] for r in kept] == ["r2"], kept

def test_a_missing_dataset_is_reported_not_raised_from_sqlite() -> None:
    """Importing must not touch the disk, and a missing dataset must say so plainly."""
    try:
        tools.connect(dataset=os.path.join(tempfile.gettempdir(), "no-such-dataset-dir"))
    except FileNotFoundError as exc:
        assert "No dataset at" in str(exc) and "case_scopes.sqlite" in str(exc), str(exc)
        assert "beside this code" in str(exc), "the message does not say what to do: %s" % exc
    else:
        raise AssertionError("a missing dataset was accepted")


def test_a_malformed_request_is_caught_before_any_model_call() -> None:
    good = {"case_id": "c", "campaign_id": "c2", "as_of": "2026-12-16", "decision_deadline": "2026-12-19",
            "budget_usd": "125", "success_event": "e", "secondary_metric": "m", "secondary_operator": "<="}
    assert agent.validate_request(good) == []
    for field, value, expect in [("budget_usd", "0", "positive"), ("budget_usd", "abc", "not a number"),
                                 ("as_of", "16/12/2026", "not an ISO date"), ("success_event", "", "missing"),
                                 ("campaign_id", "   ", "missing")]:
        bad = agent.validate_request({**good, field: value})
        assert bad and any(expect in b for b in bad), "%s=%r: %s" % (field, value, bad)
    # and the whole point: it runs without a client, so a bad row costs nothing
    plan = agent.run_case({**good, "budget_usd": "abc"}, client=None)
    assert agent.validate(plan) == [] and plan["allocations"] == []
    assert "could not be planned" in plan["rationale"]


def test_a_failing_tool_returns_an_error_to_the_model_instead_of_ending_the_run() -> None:
    before = len(agent.CALLS)
    logging.disable(logging.CRITICAL)  # the expected traceback is noise in the test output
    try:
        out = json.loads(agent.get_case_scopes())  # type: ignore[call-arg]  a missing argument
    finally:
        logging.disable(logging.NOTSET)
    assert isinstance(out, dict) and "error" in out, out
    assert agent.CALLS[-1]["tool"] == "get_case_scopes" and agent.CALLS[-1]["error"]
    assert len(agent.CALLS) == before + 1, "the failed call was not logged"


def test_logging_the_calls_did_not_break_the_schemas_sent_to_the_model() -> None:
    """functools.wraps must keep the signature beta_tool derives the schema from."""
    for tool in agent.REGISTRY:
        sent = tool.to_dict()
        assert sent["name"] in agent.TOOL_SPECS, sent["name"]
        assert sent["input_schema"]["properties"], "%s lost its arguments to the wrapper" % sent["name"]

if __name__ == "__main__":
    for name, fn in sorted(vars().copy().items()):
        if name.startswith("test_"):
            fn()
            print("PASS", name)
    print("agent self-checks: ALL PASS")
