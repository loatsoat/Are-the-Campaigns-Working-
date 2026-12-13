"""Campaign budget agent: one plan per scored marketing request.

Usage:
    py -3 code/main.py                      # full run -> output.csv at the repo root
    py -3 code/main.py --sample             # sample requests -> sample_run.csv
"""
import sqlite3
from typing import Any
import argparse
import csv
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import compose
import intent
import plan
import test_feasibility
import tools

ROOT = tools.ROOT
COLUMNS = ["case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json",
           "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale"]


def plan_case(con: sqlite3.Connection, request: dict[str, Any]) -> dict[str, Any]:
    as_of = request["as_of"]
    scopes = tools.get_case_scopes(con, request["case_id"])
    candidates, ad_limits = plan.build_candidates(con, request, scopes, as_of)
    allocations, unallocated, fundable, skipped = plan.allocate(request, candidates)
    delivery_ids = [d for c in candidates for d in c["delivery_ids"]]

    # Test feasibility, only where the request publishes a per-arm price. The money
    # available for a test is the budget left after the rollout; unallocated_budget_usd
    # is untouched by it, as the contract requires.
    # How many arms the test is priced for comes from the records, not a constant: the
    # campaign's own completed comparisons where any are visible, else the design's arms.
    ab_rows = tools.get_ab_tests(con, delivery_ids, as_of)
    arms, arms_basis = test_feasibility.arm_count(request, ab_rows)
    terms = test_feasibility.scan(request, ab_rows)
    feasibility = None
    allocated = sum(float(a["allocation_usd"]) for a in allocations)
    if terms:
        window, lag = tools.observed_timing(con, delivery_ids, request["secondary_metric"])
        feasibility = test_feasibility.assess(request, terms, allocated, window, lag)
    else:
        # Some requests price the test from a signed quote in the spend limits instead,
        # with its own population and timing rules; those are parsed from ad_limits.
        slots = test_feasibility.slot_terms(
            [l["reason"] for l in ad_limits if l.get("reason")], as_of, arms, arms_basis)
        if slots:
            feasibility = test_feasibility.assess_slots(request, slots, allocated)

    comps = compose.comparisons(con, candidates, allocations, request, as_of, delivery_ids,
                                feasibility,
                                arms, arms_basis)
    peer = intent.peer_benchmark(con, request, as_of)  # benchmark only; never funded
    recs = compose.creative_recommendations(con, candidates, allocations, as_of, peer)
    decision_metrics = []
    for c in candidates:
        entry = {"ad_variant_id": c["ad_variant_id"],
                 "scope": {"scope_id": c["scope_id"]},
                 "primary": c["primary"],
                 "secondary": {k: v for k, v in c["secondary"].items()
                               if k not in ("numerator", "denominator")}}
        if "projected_outcomes" in c:  # full-budget reservation: show the forecast inputs
            entry["forecast"] = {
                "reservation_price_usd": c["reservation_price_usd"],
                "projected_outcomes": c["projected_outcomes"],
                "contribution_per_outcome_usd": c["contribution_usd"],
                "basis": "historical %g qualifying outcomes on $%g of observed spend in %s"
                         % (c["outcomes"], c["spend_usd"], c["scope_id"]),
            }
        decision_metrics.append(entry)
    return {
        "case_id": request["case_id"],
        "allocations_json": allocations,
        "unallocated_budget_usd": unallocated,
        "decision_metrics_json": decision_metrics,
        "creative_recommendations_json": recs,
        "comparisons_json": comps,
        "evidence_refs_json": compose.evidence_refs(request, candidates, allocations, skipped,
                                                    comps, recs, ad_limits),
        "rationale": compose.rationale(request, allocations, unallocated, fundable, skipped,
                                       intent.brief_goal(request["campaign_id"])[0]),
        "_feasibility": feasibility,
        "_terms": terms,
    }


def run(requests_csv: str, out_csv: str, extraction_report: bool = True) -> list[dict[str, Any]]:
    con = tools.connect()
    tools.build_brief_index(con)
    with open(requests_csv, newline="", encoding="utf-8") as fh:
        requests = list(csv.DictReader(fh))
    rows = [plan_case(con, r) for r in requests]
    with open(out_csv, "w", newline="", encoding="utf-8") as fh:
        # LF, not the csv module's default CRLF: the contract requires it
        writer = csv.DictWriter(fh, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: (json.dumps(v, ensure_ascii=False) if k.endswith("_json") else v)
                             for k, v in row.items() if not k.startswith("_")})
    # The sample run must not touch it: it would overwrite the scored run's report
    # with 37 rows that contain no priced request at all.
    if extraction_report:
        write_extraction_report(requests, rows, os.path.join(ROOT, "extraction_report.json"))
    return rows


def write_extraction_report(requests: list[dict[str, Any]], rows: list[dict[str, Any]], path: str) -> str:
    """Counts and per-case extractions for the requests that publish test prices."""
    by_case = {r["case_id"]: r for r in rows}
    priced, dated = [], []
    cases = {}
    for request in requests:
        row = by_case.get(request["case_id"])
        terms, feasibility = (row or {}).get("_terms"), (row or {}).get("_feasibility")
        if not terms:
            continue
        priced.append(request["case_id"])
        # counted only where the request names a review date, not merely where the
        # field is present: with no date stated the verdict is null
        if (feasibility or {}).get("fits_deadline") is not None:
            dated.append(request["case_id"])
        cases[request["case_id"]] = {
            "campaign_id": request["campaign_id"],
            "budget_usd": float(request["budget_usd"]),
            "as_of": request["as_of"],
            "decision_deadline": request["decision_deadline"],
            "per_arm_usd": terms["per_arm_usd"],
            "arms": terms["arms"],
            "one_time_fee_usd": terms["one_time_fee_usd"],
            "allocated_usd": round(sum(float(a["allocation_usd"]) for a in row["allocations_json"]), 2),
            "unallocated_budget_usd": row["unallocated_budget_usd"],
            **{k: v for k, v in feasibility.items()},
        }
    report = {
        "total_requests": len(requests),
        "total_with_price": len(priced),
        "total_with_deadline": len(dated),
        "case_ids": priced,
        "cases": cases,
    }
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
    return report


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", action="store_true", help="run the 37 sample requests instead")
    args = ap.parse_args()
    if args.sample:
        src, dst = os.path.join(ROOT, "dataset", "sample_marketing_requests.csv"), os.path.join(ROOT, "sample_run.csv")
    else:
        src, dst = os.path.join(ROOT, "dataset", "marketing_requests.csv"), os.path.join(ROOT, "output.csv")
    rows = run(src, dst, extraction_report=not args.sample)
    print("wrote %d plans to %s" % (len(rows), dst))


if __name__ == "__main__":
    main()
