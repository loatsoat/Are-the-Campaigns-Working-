"""Negative tests: each check must fire on a deliberately broken plan."""
from typing import Any
import csv
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
# generated artifacts sit beside dataset/: two levels up in the repository, one in the
# flat archive. Search for it rather than assume the nesting.
for _base in (os.path.dirname(os.path.dirname(HERE)), os.path.dirname(HERE), os.getcwd()):
    if os.path.isdir(os.path.join(_base, "dataset")):
        ROOT = _base
        break
else:
    ROOT = os.path.dirname(os.path.dirname(HERE))
SCRATCH = os.path.join(HERE, "_test_tmp")
csv.field_size_limit(10 ** 7)


def _load(path: str) -> list[dict[str, Any]]:
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _write(rows: list[dict[str, Any]], path: str) -> None:
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


SAMPLE_REQUESTS = os.path.join(ROOT, "dataset", "sample_marketing_requests.csv")
FULL_REQUESTS = os.path.join(ROOT, "dataset", "marketing_requests.csv")


def _run(path: str, requests: str = SAMPLE_REQUESTS) -> dict[str, Any]:
    out = subprocess.run([sys.executable, "-I", os.path.join(HERE, "main.py"),
                          "--submission", path, "--requests", requests],
                         capture_output=True, text=True, cwd=ROOT)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)["checks"]


def mutate_budget(rows: list[dict[str, Any]]) -> None:
    rows[0]["unallocated_budget_usd"] = str(float(rows[0]["unallocated_budget_usd"]) + 25)


def mutate_constraint(rows: list[dict[str, Any]]) -> None:
    """Fund a placement that the records show breaching the secondary limit (case_01 ad_13 in Boston)."""
    for r in rows:
        if r["case_id"] == "case_01":
            allocations = json.loads(r["allocations_json"])
            allocations.append({"ad_variant_id": "ad_13", "scope": {"scope_id": "scope_110"},
                                "allocation_usd": 15})
            r["allocations_json"] = json.dumps(allocations)
            r["unallocated_budget_usd"] = "0"


def mutate_evidence(rows: list[dict[str, Any]]) -> None:
    """Restate a primary metric that the records contradict, and drop the citations."""
    m = json.loads(rows[0]["decision_metrics_json"])
    m[0]["primary"]["value"] = 0.01
    rows[0]["decision_metrics_json"] = json.dumps(m)
    rows[0]["evidence_refs_json"] = "[]"


def mutate_comparison(rows: list[dict[str, Any]]) -> None:
    rows[0]["comparisons_json"] = json.dumps([
        {"status": "analyzed", "comparison_id": "ab-test_999", "arms": ["arm_99"],
         "varied": [], "held_fixed": [], "finding": "invented"},
        {"status": "proposed", "comparison_id": None, "arms": ["a", "b"],
         "varied": ["x"], "held_fixed": [], "finding": "no decision rule"}])


def mutate_completeness(rows: list[dict[str, Any]]) -> None:
    rows[0]["rationale"] = ""


# The 14 requests that publish a per-arm test price are all outside the sample set,
# so these two mutations run against the full submission.
PRICED_CASE = "case_121"  # text fixes the cost at 2 x $27 per arm plus a one-time $6 fee


def mutate_test_cost(rows: list[dict[str, Any]]) -> None:
    """Misstate a test cost that the request text pins down exactly."""
    for r in rows:
        if r["case_id"] == PRICED_CASE:
            comps = json.loads(r["comparisons_json"])
            for c in comps:
                if "estimated_cost_usd" in c:
                    c["estimated_cost_usd"] = 12.0
            r["comparisons_json"] = json.dumps(comps)


def mutate_test_cost_deducted(rows: list[dict[str, Any]]) -> None:
    """The failure this check exists for: deduct the test cost from the unallocated budget."""
    for r in rows:
        if r["case_id"] == PRICED_CASE:
            comps = json.loads(r["comparisons_json"])
            cost = next((c["estimated_cost_usd"] for c in comps if "estimated_cost_usd" in c), 0)
            r["unallocated_budget_usd"] = str(float(r["unallocated_budget_usd"]) - cost)


def mutate_invented_deadline(rows: list[dict[str, Any]]) -> None:
    """Assert a timing verdict where the request names no review date to judge it by.

    This is the bug the review-date fix removed: decision_deadline was treated as the
    date the test must report by, turning "unknown" into a confident false.
    """
    for r in rows:
        if r["case_id"] == PRICED_CASE:
            comps = json.loads(r["comparisons_json"])
            for c in comps:
                if "fits_deadline" in c:
                    c["fits_deadline"] = False
            r["comparisons_json"] = json.dumps(comps)


SLOT_CASE = "case_433"  # test terms come from a signed ad_limits quote, not the request text


def mutate_superseded_quote(rows: list[dict[str, Any]]) -> None:
    """Book the superseded provisional quote: 28 available per arm at $19.

    Those figures sit in a row the data marks as quoted before the audience roster was
    deduplicated. Using them makes the blocked standard slot look bookable.
    """
    for r in rows:
        if r["case_id"] == SLOT_CASE:
            comps = json.loads(r["comparisons_json"])
            for c in comps:
                for o in c.get("slot_options") or []:
                    if o["slot"] == "standard":
                        o["estimated_cost_usd"] = 19.0
                        o["available_per_arm"] = 28
            r["comparisons_json"] = json.dumps(comps)


def mutate_slot_result_date(rows: list[dict[str, Any]]) -> None:
    """Shift a slot's result date so the blocked slot reports as on time."""
    for r in rows:
        if r["case_id"] == SLOT_CASE:
            comps = json.loads(r["comparisons_json"])
            for c in comps:
                for o in c.get("slot_options") or []:
                    if o["slot"] == "standard":
                        o["result_date"] = "2026-02-24"
                        o["timing_ok"] = True
            r["comparisons_json"] = json.dumps(comps)



def mutate_plausible_price(rows: list[dict[str, Any]]) -> None:
    """A price that composes from the quote's figures but is not the price it states.

    case_433's standard slot is quoted at $28 total for both arms. $44 is twice the
    accelerated slot's $22, which the earlier loose check accepted as "composes from the
    row's own numbers". The tightened check reads the phrasing instead of the digits.
    """
    for r in rows:
        if r["case_id"] == SLOT_CASE:
            comps = json.loads(r["comparisons_json"])
            for c in comps:
                for o in c.get("slot_options") or []:
                    if o["slot"] == "standard":
                        o["estimated_cost_usd"] = 44.0
            r["comparisons_json"] = json.dumps(comps)



def mutate_wrong_arm_count(rows: list[dict[str, Any]]) -> None:
    """Price the test for three arms where the records support two.

    The arm count used to be a module constant, so no check could disagree with it.
    It is derived from the records now, which means it can be wrong and caught.
    """
    for r in rows:
        if r["case_id"] == SLOT_CASE:
            comps = json.loads(r["comparisons_json"])
            for c in comps:
                if "arm_count" in c:
                    c["arm_count"] = 3
            r["comparisons_json"] = json.dumps(comps)



PENDING_CASE = "case_227"  # ad_123's outcome report is neither settled nor restated by the cutoff


def mutate_pending_zero(rows: list[dict[str, Any]]) -> None:
    """Reinstate the bug that passed every check: an unknown count scored as zero.

    net_value with no visible outcome count becomes exactly -spend, a concrete figure
    for evidence that does not exist. The old evaluator could not see it, because it
    asked the planner's own build_candidates for the expected value.
    """
    for r in rows:
        if r["case_id"] == PENDING_CASE:
            metrics = json.loads(r["decision_metrics_json"])
            for m in metrics:
                if m["ad_variant_id"] == "ad_123" and m["primary"]["value"] is None:
                    m["primary"]["value"] = -94.21
                    m["primary"]["status"] = "confirmed"
            r["decision_metrics_json"] = json.dumps(metrics)



FULL_CASES = [("test_feasibility", mutate_test_cost),
              ("test_feasibility", mutate_test_cost_deducted),
              ("test_feasibility", mutate_invented_deadline),
              ("test_feasibility", mutate_superseded_quote),
              ("test_feasibility", mutate_slot_result_date),
              ("test_feasibility", mutate_plausible_price),
              ("test_feasibility", mutate_wrong_arm_count),
              ("evidence_backing", mutate_pending_zero)]

CASES = [("budget_balance", mutate_budget),
         ("constraint_compliance", mutate_constraint),
         ("evidence_backing", mutate_evidence),
         ("comparison_validity", mutate_comparison),
         ("completeness", mutate_completeness)]


def main() -> int:
    source = os.path.join(ROOT, "sample_run.csv")
    assert os.path.exists(source), "run `py -3 code/main.py --sample` first"
    os.makedirs(SCRATCH, exist_ok=True)
    clean = _run(source)
    assert all(c["failed"] == 0 for c in clean.values()), "clean run should pass every check: %s" % clean

    failures = []
    for name, mutate in CASES:
        rows = _load(source)
        mutate(rows)
        path = os.path.join(SCRATCH, "broken_%s.csv" % name)
        _write(rows, path)
        checks = _run(path)
        if checks[name]["failed"] < 1:
            failures.append("%s did not fire when violated" % name)
        else:
            print("ok  %-22s fires (%d case(s) failed)" % (name, checks[name]["failed"]))

    full = os.path.join(ROOT, "output.csv")
    if not os.path.exists(full):
        failures.append("output.csv missing; run `py -3 code/main.py` to exercise test_feasibility")
    else:
        if _run(full, FULL_REQUESTS)["test_feasibility"]["failed"]:
            failures.append("clean full run already fails test_feasibility")
        for name, mutate in FULL_CASES:
            rows = _load(full)
            mutate(rows)
            path = os.path.join(SCRATCH, "broken_%s.csv" % mutate.__name__)
            _write(rows, path)
            checks = _run(path, FULL_REQUESTS)
            if checks[name]["failed"] < 1:
                failures.append("%s did not fire for %s" % (name, mutate.__name__))
            else:
                print("ok  %-22s fires on %s (%d case(s) failed)"
                      % (name, mutate.__name__, checks[name]["failed"]))
    if failures:
        print("\nFAILED:\n  " + "\n  ".join(failures))
        return 1
    print("\nall %d violations fire the right check" % (len(CASES) + len(FULL_CASES)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
