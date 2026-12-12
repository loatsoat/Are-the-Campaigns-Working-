"""Negative tests: each check must fire on a deliberately broken plan."""
import csv
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SCRATCH = os.path.join(HERE, "_test_tmp")
csv.field_size_limit(10 ** 7)


def _load(path):
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _write(rows, path):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def _run(path):
    out = subprocess.run([sys.executable, "-I", os.path.join(HERE, "main.py"),
                          "--submission", path,
                          "--requests", os.path.join(ROOT, "dataset", "sample_marketing_requests.csv")],
                         capture_output=True, text=True, cwd=ROOT)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)["checks"]


def mutate_budget(rows):
    rows[0]["unallocated_budget_usd"] = str(float(rows[0]["unallocated_budget_usd"]) + 25)


def mutate_constraint(rows):
    """Fund a placement that the records show breaching the secondary limit (case_01 ad_13 in Boston)."""
    for r in rows:
        if r["case_id"] == "case_01":
            allocations = json.loads(r["allocations_json"])
            allocations.append({"ad_variant_id": "ad_13", "scope": {"scope_id": "scope_110"},
                                "allocation_usd": 15})
            r["allocations_json"] = json.dumps(allocations)
            r["unallocated_budget_usd"] = "0"


def mutate_evidence(rows):
    """Restate a primary metric that the records contradict, and drop the citations."""
    m = json.loads(rows[0]["decision_metrics_json"])
    m[0]["primary"]["value"] = 0.01
    rows[0]["decision_metrics_json"] = json.dumps(m)
    rows[0]["evidence_refs_json"] = "[]"


def mutate_comparison(rows):
    rows[0]["comparisons_json"] = json.dumps([
        {"status": "analyzed", "comparison_id": "ab-test_999", "arms": ["arm_99"],
         "varied": [], "held_fixed": [], "finding": "invented"},
        {"status": "proposed", "comparison_id": None, "arms": ["a", "b"],
         "varied": ["x"], "held_fixed": [], "finding": "no decision rule"}])


def mutate_completeness(rows):
    rows[0]["rationale"] = ""


CASES = [("budget_balance", mutate_budget),
         ("constraint_compliance", mutate_constraint),
         ("evidence_backing", mutate_evidence),
         ("comparison_validity", mutate_comparison),
         ("completeness", mutate_completeness)]


def main():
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
    if failures:
        print("\nFAILED:\n  " + "\n  ".join(failures))
        return 1
    print("\nall %d checks fire on a violation" % len(CASES))
    return 0


if __name__ == "__main__":
    sys.exit(main())
