"""Campaign budget agent: one plan per scored marketing request.

Usage:
    py -3 code/main.py                      # full run -> output.csv at the repo root
    py -3 code/main.py --sample             # sample requests -> sample_run.csv
"""
import argparse
import csv
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import compose
import plan
import tools

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COLUMNS = ["case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json",
           "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale"]


def plan_case(con, request):
    as_of = request["as_of"]
    scopes = tools.get_case_scopes(con, request["case_id"])
    candidates, ad_limits = plan.build_candidates(con, request, scopes, as_of)
    allocations, unallocated, fundable, skipped = plan.allocate(request, candidates)
    delivery_ids = [d for c in candidates for d in c["delivery_ids"]]
    comps = compose.comparisons(con, candidates, allocations, request, as_of, delivery_ids)
    recs = compose.creative_recommendations(con, candidates, allocations, as_of)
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
        "rationale": compose.rationale(request, allocations, unallocated, fundable, skipped),
    }


def run(requests_csv, out_csv):
    con = tools.connect()
    tools.build_brief_index(con)
    with open(requests_csv, newline="", encoding="utf-8") as fh:
        requests = list(csv.DictReader(fh))
    rows = [plan_case(con, r) for r in requests]
    with open(out_csv, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: (json.dumps(v, ensure_ascii=False) if k.endswith("_json") else v)
                             for k, v in row.items()})
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", action="store_true", help="run the 37 sample requests instead")
    args = ap.parse_args()
    if args.sample:
        src, dst = os.path.join(ROOT, "dataset", "sample_marketing_requests.csv"), os.path.join(ROOT, "sample_run.csv")
    else:
        src, dst = os.path.join(ROOT, "dataset", "marketing_requests.csv"), os.path.join(ROOT, "output.csv")
    rows = run(src, dst)
    print("wrote %d plans to %s" % (len(rows), dst))


if __name__ == "__main__":
    main()
