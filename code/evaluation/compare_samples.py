"""Phase 6: compare the agent's sample run against the published worked plans."""
from typing import Any
import csv
import json
import os
import sys

csv.field_size_limit(10 ** 7)
_HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = next((b for b in (os.path.dirname(os.path.dirname(_HERE)), os.path.dirname(_HERE))
             if os.path.isdir(os.path.join(b, "dataset"))),
            os.path.dirname(os.path.dirname(_HERE)))


def _rows(path: str) -> dict[str, Any]:
    with open(path, newline="", encoding="utf-8") as fh:
        return {r["case_id"]: r for r in csv.DictReader(fh)}


def _allocs(row: dict[str, Any]) -> list[tuple[str, str, float]]:
    return sorted((a["ad_variant_id"], a["scope"]["scope_id"], float(a["allocation_usd"]))
                  for a in json.loads(row["allocations_json"]))


def _metrics(row: dict[str, Any]) -> dict[str, Any]:
    return {(m["ad_variant_id"], m["scope"]["scope_id"]): m
            for m in json.loads(row["decision_metrics_json"])}


def main() -> int:
    expected = _rows(os.path.join(ROOT, "dataset", "sample_output.csv"))
    actual = _rows(os.path.join(ROOT, "sample_run.csv"))
    exact = metric_entries = metric_agree = 0
    for cid, exp in sorted(expected.items()):
        got = actual.get(cid)
        if got is None:
            print("%-9s MISSING from sample_run.csv" % cid)
            continue
        same_plan = (_allocs(exp) == _allocs(got)
                     and abs(float(exp["unallocated_budget_usd"]) - float(got["unallocated_budget_usd"])) < 0.01)
        exact += same_plan
        em, gm = _metrics(exp), _metrics(got)
        for key, e in em.items():
            metric_entries += 1
            g = gm.get(key)
            metric_agree += bool(g and
                                 (e["primary"].get("value"), e["primary"].get("status")) ==
                                 (g["primary"].get("value"), g["primary"].get("status")) and
                                 (e["secondary"].get("value"), e["secondary"].get("status"),
                                  e["secondary"].get("meets_limit")) ==
                                 (g["secondary"].get("value"), g["secondary"].get("status"),
                                  g["secondary"].get("meets_limit")))
        if not same_plan:
            print("%-9s PLAN DIFFERS\n  expected %s  unallocated %s\n  got      %s  unallocated %s"
                  % (cid, _allocs(exp), exp["unallocated_budget_usd"],
                     _allocs(got), got["unallocated_budget_usd"]))
    print("\nallocation + unallocated match: %d / %d cases" % (exact, len(expected)))
    print("decision metric entries match:  %d / %d" % (metric_agree, metric_entries))
    return 0 if exact == len(expected) and metric_agree == metric_entries else 1


if __name__ == "__main__":
    sys.exit(main())
