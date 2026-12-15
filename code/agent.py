"""Thin end-to-end agent slice: one request in, one validated plan out, one CSV row.

The model owns the decision. It reads the request, chooses which retrieval tool to
call and when to stop, and emits the plan as JSON. This module only supplies the
tools, caps the loop, validates what comes back and writes the row.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from typing import Any

import anthropic
from anthropic import beta_tool

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tools as T  # noqa: E402  the repo's existing SQLite retrieval layer

MODEL = "claude-opus-5-5"
MAX_ITERATIONS = 12
SCHEMA_RETRIES = 3
HEADER = ["case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json",
          "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale"]
JSON_COLUMNS = ["allocations", "decision_metrics", "creative_recommendations", "comparisons", "evidence_refs"]
STATUSES = {"funded", "partially_funded", "declined_cap", "declined_secondary", "declined_insufficient_evidence"}

_HERE = os.path.dirname(os.path.abspath(__file__))
_CON = T.connect()


@beta_tool
def case_scopes(case_id: str) -> str:
    """Return every placement in scope for this request, with its eligibility flag and spend cap.

    Call this first: an ineligible scope can never be funded, and the scope IDs it
    returns are the input to the other tools. It does not contain performance figures.

    Args:
        case_id: The scored request ID, e.g. case_36.
    """
    return json.dumps(T.get_case_scopes(_CON, case_id))


@beta_tool
def deliveries(scope_ids: list[str], as_of: str) -> str:
    """Return the ads that actually ran in these scopes on or before the cutoff.

    Use it to find which variants have history in a placement and to get the delivery
    IDs the outcome tool needs. Do not judge performance from it: impressions and
    spend are not the client's objective.

    Args:
        scope_ids: Scope IDs from case_scopes.
        as_of: Cutoff date, ISO 8601. Deliveries after it are not visible.
    """
    return json.dumps(T.get_deliveries(_CON, scope_ids, as_of))


@beta_tool
def outcome_reports(delivery_ids: list[str]) -> str:
    """Return the qualifying-outcome reports for these deliveries, with report dates.

    Use it for the client's primary metric. A report counts as evidence only when it
    was reported and settled by the case's as_of; the latest visible report per
    delivery supersedes earlier ones. An absent report is not a zero.

    Args:
        delivery_ids: Delivery IDs from deliveries.
    """
    return json.dumps(T.get_outcome_reports(_CON, delivery_ids))


def validate(plan: Any) -> list[str]:
    """Return the reasons this plan is unusable; empty means it passed."""
    bad: list[str] = []
    if not isinstance(plan, dict):
        return ["top level is %s, not an object" % type(plan).__name__]
    for key in JSON_COLUMNS:
        if not isinstance(plan.get(key), list):
            bad.append("%s must be a list" % key)
    if not isinstance(plan.get("unallocated_budget_usd"), (int, float)):
        bad.append("unallocated_budget_usd must be a number")
    if not isinstance(plan.get("rationale"), str) or not plan.get("rationale", "").strip():
        bad.append("rationale must be non-empty prose")
    for i, a in enumerate(plan.get("allocations") or []):
        if not isinstance(a, dict):
            bad.append("allocations[%d] is not an object" % i)
            continue
        if a.get("status") not in STATUSES:
            bad.append("allocations[%d].status %r is not one of %s" % (i, a.get("status"), sorted(STATUSES)))
        if not isinstance(a.get("amount_usd"), (int, float)):
            bad.append("allocations[%d].amount_usd must be a number" % i)
    return bad


def unallocated_plan(budget: float, why: str) -> dict[str, Any]:
    """The fallback a failed run falls back to: nothing funded, and the reason said."""
    return {"allocations": [], "unallocated_budget_usd": budget, "decision_metrics": [],
            "creative_recommendations": [], "comparisons": [], "evidence_refs": [], "rationale": why}


def run_case(request: dict[str, Any], client: anthropic.Anthropic) -> dict[str, Any]:
    """Drive the agent for one request and return a validated plan."""
    system = open(os.path.join(_HERE, "prompts", "system.md"), encoding="utf-8").read()
    schema = open(os.path.join(_HERE, "prompts", "output_schema.json"), encoding="utf-8").read()
    budget = float(request["budget_usd"])
    messages: list[Any] = [{"role": "user", "content":
                            "Request:\n%s\n\nOutput schema:\n%s" % (json.dumps(request, indent=2), schema)}]

    for attempt in range(SCHEMA_RETRIES):
        runner = client.beta.messages.tool_runner(
            model=MODEL, max_tokens=16000, system=system, messages=messages,
            tools=[case_scopes, deliveries, outcome_reports], max_iterations=MAX_ITERATIONS,
        )
        final = runner.until_done()
        text = "".join(b.text for b in final.content if b.type == "text").strip()
        if text.startswith("```"):
            text = text.split("\n", 1)[1].rsplit("```", 1)[0]
        try:
            plan = json.loads(text)
            bad = validate(plan)
        except json.JSONDecodeError as exc:
            plan, bad = None, ["not valid JSON: %s" % exc]
        if not bad:
            return plan
        # Hand the failures back rather than re-asking blind; the model sees what it broke.
        messages = messages + [{"role": "assistant", "content": text},
                               {"role": "user", "content": "That output was rejected:\n- %s\nReturn only the "
                                                           "corrected JSON object." % "\n- ".join(bad)}]
        print("attempt %d rejected: %s" % (attempt + 1, "; ".join(bad)), file=sys.stderr)

    return unallocated_plan(budget, "No schema-valid plan after %d attempts; nothing funded." % SCHEMA_RETRIES)


def to_row(case_id: str, plan: dict[str, Any]) -> list[str]:
    """Serialise a plan into the eight output.csv columns."""
    return ([case_id] + [json.dumps(plan["allocations"])] + ["%.2f" % plan["unallocated_budget_usd"]]
            + [json.dumps(plan[k]) for k in JSON_COLUMNS[1:]] + [plan["rationale"]])


def main() -> None:
    ap = argparse.ArgumentParser(description="Run the agent over one case and write a CSV.")
    ap.add_argument("--case", required=True, help="case_id to run, e.g. case_36")
    ap.add_argument("--requests", default=os.path.join(T.DATASET, "marketing_requests.csv"))
    ap.add_argument("--out", default="output.csv")
    args = ap.parse_args()

    with open(args.requests, encoding="utf-8", newline="") as fh:
        requests = [r for r in csv.DictReader(fh) if r["case_id"] == args.case]
    if not requests:
        sys.exit("no such case: %s" % args.case)

    plan = run_case(requests[0], anthropic.Anthropic())
    with open(args.out, "w", encoding="utf-8", newline="\n") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(HEADER)
        w.writerow(to_row(args.case, plan))
    print("wrote %s: 1 row, %d funded" % (args.out, len(plan["allocations"])))


if __name__ == "__main__":
    main()
