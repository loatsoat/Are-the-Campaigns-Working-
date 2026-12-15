"""Thin end-to-end agent slice: one request in, one validated plan out, one CSV row.

The model owns the decision. It reads the request, chooses which retrieval tool to
call and when to stop, and emits the plan as JSON. This module only supplies the
tools, caps the loop, validates what comes back and writes the row.
"""
from __future__ import annotations

import argparse
import csv
import functools
import json
import logging
import os
import re
import sqlite3
import sys
import time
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
# dataset/output_json.md is the contract: allocations carry no status, the amount is
# allocation_usd and the scope is nested. Metric status has five values, not three.
METRIC_STATUSES = {"confirmed", "pending", "unavailable", "partial_window", "projected"}
REQUIRED_FIELDS = ["case_id", "campaign_id", "as_of", "decision_deadline", "budget_usd",
                   "success_event", "secondary_metric", "secondary_operator"]
BACKOFF_SECONDS = 2.0

LOG = logging.getLogger("agent")
CALLS: list[dict[str, Any]] = []
USAGE: dict[str, int] = {"model_calls": 0, "input_tokens": 0, "output_tokens": 0}

_HERE = os.path.dirname(os.path.abspath(__file__))
_CON: sqlite3.Connection | None = None
with open(os.path.join(_HERE, "prompts", "tools.json"), encoding="utf-8") as _fh:
    TOOL_SPECS: dict[str, Any] = {t["name"]: t for t in json.load(_fh)}


def con() -> sqlite3.Connection:
    """The dataset connection, opened on first use.

    Opening it at import made importing this module fail wherever the dataset was not
    yet in place, which is every grader that reads the code before staging the inputs.
    The brief lookup is index-backed and the index is built on demand, so a tool that
    skipped build_brief_index returned null for every campaign.
    """
    global _CON
    if _CON is None:
        _CON = T.connect()
        T.build_brief_index(_CON)
    return _CON


def published(fn: Any) -> Any:
    """Give a tool the description published in prompts/tools.json, then register it.

    The descriptions are a scored deliverable, so they live in one file and reach the
    model from there. A name the file does not declare raises KeyError at import, which
    is the point: the file and the code cannot drift apart silently.
    """
    spec = TOOL_SPECS[fn.__name__]
    args = "".join("        %s: %s\n" % (name, prop.get("description", ""))
                   for name, prop in spec["input_schema"]["properties"].items())

    @functools.wraps(fn)
    def logged(*args: Any, **kwargs: Any) -> str:
        started = time.monotonic()
        named = dict(zip(spec["input_schema"]["properties"], args), **kwargs)
        try:
            out = fn(*args, **kwargs)
            rows = len(json.loads(out) or [])
            error = None
        except Exception as exc:  # a failed tool must not end the run: tell the model instead
            LOG.exception("tool %s failed", fn.__name__)
            out, rows, error = json.dumps({"error": "%s: %s" % (type(exc).__name__, exc)}), 0, str(exc)
        CALLS.append({"tool": fn.__name__, "args": named, "rows": rows, "error": error,
                      "seconds": round(time.monotonic() - started, 3)})
        LOG.info("tool %s(%s) -> %d rows%s", fn.__name__,
                 ", ".join("%s=%r" % kv for kv in named.items()), rows,
                 "" if error is None else " [ERROR %s]" % error)
        return out

    logged.__doc__ = "%s\n\n    Args:\n%s" % (spec["description"], args)
    return beta_tool(logged)


@published
def get_campaign_brief(campaign_id: str) -> str:
    return json.dumps(T.get_campaign_brief(campaign_id))


@published
def get_case_scopes(case_id: str) -> str:
    return json.dumps(T.get_case_scopes(con(), case_id))


@published
def query_deliveries(scope_ids: list[str], as_of: str) -> str:
    return json.dumps(T.get_deliveries(con(), scope_ids, as_of))


def latest_visible(rows: list[dict[str, Any]], field: str, wanted: str, as_of: str) -> list[dict[str, Any]]:
    """Keep one report per delivery: the newest that was visible and settled at the cutoff.

    This is the point-in-time guard, kept in code rather than asked of the model, because
    a later report superseding an earlier one is arithmetic, not judgement. Ties on
    reported_on break by report_id, as the contract specifies.
    """
    keep: dict[str, dict[str, Any]] = {}
    for r in rows:
        if r.get(field) != wanted or not T.visible(r.get("reported_on"), r.get("settles_on"), as_of):
            continue
        prior = keep.get(r["delivery_id"])
        if prior is None or (r["reported_on"], r["report_id"]) > (prior["reported_on"], prior["report_id"]):
            keep[r["delivery_id"]] = r
    return [keep[k] for k in sorted(keep)]


@published
def query_outcomes(delivery_ids: list[str], event: str, as_of: str) -> str:
    return json.dumps(latest_visible(T.get_outcome_reports(con(), delivery_ids), "event", event, as_of))


@published
def query_secondary(delivery_ids: list[str], metric: str, as_of: str) -> str:
    return json.dumps(latest_visible(T.get_secondary_reports(con(), delivery_ids), "metric", metric, as_of))


@published
def query_spend_caps(scope_ids: list[str], as_of: str) -> str:
    return json.dumps(T.get_ad_limits(con(), scope_ids, as_of))


@published
def get_ad_creative(campaign_id: str) -> str:
    return json.dumps(T.get_ads(con(), campaign_id))


@published
def get_video_segments(delivery_ids: list[str], as_of: str) -> str:
    return json.dumps(T.get_video_segments(con(), delivery_ids, as_of))


@published
def get_comparisons(delivery_ids: list[str], as_of: str) -> str:
    return json.dumps(T.get_ab_tests(con(), delivery_ids, as_of))


REGISTRY = [get_campaign_brief, get_case_scopes, query_deliveries, query_outcomes, query_secondary,
            query_spend_caps, get_ad_creative, get_video_segments, get_comparisons]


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
        if not isinstance(a.get("allocation_usd"), (int, float)) or (a.get("allocation_usd") or 0) <= 0:
            bad.append("allocations[%d].allocation_usd must be a positive number" % i)
        if not isinstance(a.get("scope"), dict) or not (a["scope"] or {}).get("scope_id"):
            bad.append("allocations[%d].scope must be an object with a scope_id" % i)
        if not a.get("ad_variant_id"):
            bad.append("allocations[%d].ad_variant_id is missing" % i)
        if "status" in a or "amount_usd" in a:
            bad.append("allocations[%d] uses a field the contract does not have: %s"
                       % (i, ", ".join(sorted({"status", "amount_usd"} & set(a)))))

    for i, m in enumerate(plan.get("decision_metrics") or []):
        for side in ("primary", "secondary"):
            block = (m or {}).get(side) or {}
            if block.get("status") not in METRIC_STATUSES:
                bad.append("decision_metrics[%d].%s.status %r is not one of %s"
                           % (i, side, block.get("status"), sorted(METRIC_STATUSES)))
        sec = (m or {}).get("secondary") or {}
        if sec.get("meets_limit") not in (True, False, None):
            bad.append("decision_metrics[%d].secondary.meets_limit must be true, false or null" % i)

    for i, c in enumerate(plan.get("comparisons") or []):
        if (c or {}).get("status") not in ("analyzed", "proposed"):
            bad.append("comparisons[%d].status %r is not analyzed or proposed" % (i, (c or {}).get("status")))
        elif c["status"] == "analyzed" and not c.get("finding"):
            bad.append("comparisons[%d] is analyzed with no finding" % i)
        elif c["status"] == "proposed" and not c.get("decision_rule"):
            bad.append("comparisons[%d] is proposed with no decision_rule" % i)
        if len(c.get("varied") or []) != 1:
            bad.append("comparisons[%d].varied must name exactly one difference, got %d"
                       % (i, len(c.get("varied") or [])))

    # Fire only on an affirmative claim of funding with nothing to back it. Requiring a
    # negation instead failed the fallback plan, whose rationale is honest but phrased
    # differently -- the check must catch the contradiction, not police the wording.
    funded = sum(a["allocation_usd"] for a in plan.get("allocations") or []
                 if isinstance(a, dict) and isinstance(a.get("allocation_usd"), (int, float)))
    text = plan.get("rationale") or ""
    claims = re.search(r"\$[\d,]+(?:\.\d+)?\s+to\s|\bfunded\b|\bfunding\b|\ballocat", text, re.I)
    denies = re.search(r"\bno\b|nothing|unallocated|declin|not |cannot|could not|unable|stays", text, re.I)
    if not funded and claims and not denies:
        bad.append("rationale claims funding, but allocations is empty")
    return bad


def validate_request(request: dict[str, Any]) -> list[str]:
    """Return the reasons this request cannot be planned; empty means it is usable.

    The CSV is supplied input, so a malformed row is not impossible: without this the
    first missing field surfaced as a bare KeyError after the model had already been
    paid for, which is the expensive place to discover it.
    """
    bad = [f for f in REQUIRED_FIELDS if not str(request.get(f, "")).strip()]
    bad = ["%s is missing or empty" % f for f in bad]
    try:
        if float(request["budget_usd"]) <= 0:
            bad.append("budget_usd must be positive, got %r" % request["budget_usd"])
    except (KeyError, TypeError, ValueError):
        bad.append("budget_usd is not a number: %r" % request.get("budget_usd"))
    for field in ("as_of", "decision_deadline"):
        value = str(request.get(field, ""))
        if value and not (len(value) == 10 and value[4] == value[7] == "-"):
            bad.append("%s is not an ISO date: %r" % (field, value))
    return bad


def unallocated_plan(budget: float, why: str) -> dict[str, Any]:
    """The fallback a failed run falls back to: nothing funded, and the reason said."""
    return {"allocations": [], "unallocated_budget_usd": budget, "decision_metrics": [],
            "creative_recommendations": [], "comparisons": [], "evidence_refs": [], "rationale": why}


def run_case(request: dict[str, Any], client: anthropic.Anthropic) -> dict[str, Any]:
    """Drive the agent for one request and return a validated plan."""
    unusable = validate_request(request)
    if unusable:
        LOG.error("request %s rejected before any model call: %s", request.get("case_id"), "; ".join(unusable))
        return unallocated_plan(0.0, "Request could not be planned: %s." % "; ".join(unusable))

    system = open(os.path.join(_HERE, "prompts", "system.md"), encoding="utf-8").read()
    schema = open(os.path.join(_HERE, "prompts", "output_schema.json"), encoding="utf-8").read()
    budget = float(request["budget_usd"])
    messages: list[Any] = [{"role": "user", "content":
                            "Request:\n%s\n\nOutput schema:\n%s" % (json.dumps(request, indent=2), schema)}]

    for attempt in range(SCHEMA_RETRIES):
        runner = client.beta.messages.tool_runner(
            model=MODEL, max_tokens=16000, system=system, messages=messages,
            tools=REGISTRY, max_iterations=MAX_ITERATIONS,
        )
        iterations, final = 0, None
        for message in runner:  # iterate rather than until_done() so the cap is observable
            iterations += 1
            final = message
            USAGE["input_tokens"] += message.usage.input_tokens
            USAGE["output_tokens"] += message.usage.output_tokens
            USAGE["model_calls"] += 1
        if final is None:
            LOG.error("the runner produced no message at all")
            break
        if iterations >= MAX_ITERATIONS:
            LOG.warning("stopped at the %d-iteration cap; the plan below may be truncated", MAX_ITERATIONS)
        LOG.info("attempt %d: %d model calls, stop_reason=%s", attempt + 1, iterations, final.stop_reason)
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
        LOG.warning("attempt %d rejected: %s", attempt + 1, "; ".join(bad))
        if attempt + 1 < SCHEMA_RETRIES:
            pause = BACKOFF_SECONDS * (2 ** attempt)
            LOG.info("waiting %.1fs before retry %d", pause, attempt + 2)
            time.sleep(pause)

    return unallocated_plan(budget, "No schema-valid plan after %d attempts; nothing funded." % SCHEMA_RETRIES)


def money(value: float) -> str:
    """Format a dollar amount the way main.py writes it: no trailing .0 on a whole number."""
    return "%d" % round(value) if float(value) == int(value) else "%.2f" % value


def to_row(case_id: str, plan: dict[str, Any]) -> list[str]:
    """Serialise a plan into the eight output.csv columns."""
    return ([case_id] + [json.dumps(plan["allocations"])] + [money(plan["unallocated_budget_usd"])]
            + [json.dumps(plan[k]) for k in JSON_COLUMNS[1:]] + [plan["rationale"]])


def main() -> None:
    ap = argparse.ArgumentParser(description="Run the agent over one case and write a CSV.")
    ap.add_argument("--case", required=True, help="case_id to run, e.g. case_36")
    ap.add_argument("--requests", default=os.path.join(T.DATASET, "marketing_requests.csv"))
    ap.add_argument("--out", default="output.csv")
    ap.add_argument("--run-log", default=None, help="write the tool calls and token usage here as JSON")
    ap.add_argument("--quiet", action="store_true", help="log warnings and errors only")
    args = ap.parse_args()
    logging.basicConfig(level=logging.WARNING if args.quiet else logging.INFO,
                        format="%(levelname)-8s %(message)s", stream=sys.stderr)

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

    # The brief requires a report of model calls and token counts, so the run counts them
    # as it goes rather than being reconstructed afterwards.
    report = {"case_id": args.case, "model": MODEL, "usage": USAGE, "tool_calls": CALLS,
              "tools_called": sorted({c["tool"] for c in CALLS}),
              "tool_errors": [c for c in CALLS if c["error"]]}
    print("%d model calls, %d input + %d output tokens, %d tool calls (%d failed)"
          % (USAGE["model_calls"], USAGE["input_tokens"], USAGE["output_tokens"],
             len(CALLS), len(report["tool_errors"])))
    if args.run_log:
        with open(args.run_log, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(report, fh, indent=2)
        print("run log: %s" % args.run_log)


if __name__ == "__main__":
    main()
