"""Fifty adversarial cases the dataset does not contain, each with its answer written first.

The 500 scored cases are real and therefore polite: budgets are positive, caps are
generous, ties are rare. This file builds the cases that would embarrass the allocator
and states the expected allocation before running it, so the comparison is against
arithmetic worked out by hand and not against whatever the code happens to produce.

    py -3 code/evaluation/stress_allocator.py

Five categories, ten cases each:

  1 zero budget             nothing to split, and no negative or phantom allocation
  2 every candidate blocked  a breached limit is not a cheap placement
  3 exact efficiency tie     identical to ten decimals: the tie-break must be stated
  4 variant cap below budget the cap binds and the rest stays unallocated
  5 shared placement cap     three variants drawing down one placement's budget

Each case reports expected and actual. A mismatch is reported, not fixed.
"""
from typing import Any
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
for _candidate in (os.path.join(os.path.dirname(os.path.dirname(HERE)), "code"),
                   os.path.dirname(HERE)):
    if os.path.isfile(os.path.join(_candidate, "tools.py")):
        sys.path.insert(0, _candidate)
        break

import plan  # the allocator under test; this file is the test, so it may import it
import tools

ROOT = tools.ROOT


def request(
        case_id: str,
        budget: float,
        objective: str = 'cost_per_outcome',
        question: str = '',
        limit: float = 5.0,
) -> dict[str, Any]:
    return {"case_id": case_id, "budget_usd": str(budget), "objective": objective,
            "question": question, "as_of": "2026-06-30", "success_event": "signup",
            "secondary_metric": "refund_rate", "secondary_operator": "<=",
            "secondary_limit_pct": str(limit), "outcome_value_usd": "",
            "incentive_cost_usd": "", "campaign_id": "campaign_x",
            "decision_deadline": "2026-07-31"}


def candidate(
        ad: str,
        scope: str,
        spend: float,
        outcomes: float | None,
        ad_cap: float | None = None,
        scope_cap: float | None = None,
        meets: bool = True,
        value: float | None = None,
        status: str = 'confirmed',
        name: str = 'cost_per_outcome',
) -> dict[str, Any]:
    """One (ad, placement) the allocator may fund, with its evidence already settled."""
    if value is None:
        value = round(spend / outcomes, 2) if outcomes else None
    return {"ad_variant_id": ad, "scope_id": scope, "delivery_ids": ["d-%s" % ad],
            "spend_usd": spend, "outcomes": outcomes,
            "primary": {"name": name, "value": value, "unit": "USD", "status": status},
            "secondary": {"name": "refund_rate", "value": 1.0 if meets else 90.0,
                          "unit": "percent", "status": "confirmed", "operator": "<=",
                          "limit": 5.0, "meets_limit": meets},
            "ad_cap_usd": ad_cap, "scope_cap_usd": scope_cap, "contribution_usd": None,
            "evidence": ["outcome-report-%s" % ad],
            "ad": {"ad_id": ad}, "scope": {"scope_id": scope}}


def money(value: float) -> float | int:
    """The allocator writes whole dollars as ints; compare the same way."""
    value = round(float(value), 2)
    return int(value) if value == int(value) else value


def run(case: dict[str, Any]) -> dict[str, Any]:
    """Run the allocator and describe what it did in the same shape as the expectation."""
    allocations, unallocated, _fundable, skipped = plan.allocate(case["request"],
                                                                 [dict(c) for c in case["candidates"]])
    got = {"allocations": [[a["ad_variant_id"], a["scope"]["scope_id"],
                            money(a["allocation_usd"])] for a in allocations],
           "unallocated_usd": money(unallocated)}
    case["actual"] = got
    case["match"] = (got["allocations"] == case["expected"]["allocations"]
                     and abs(got["unallocated_usd"] - case["expected"]["unallocated_usd"]) < 0.005)
    if not case["match"]:
        case["skip_reasons"] = [[c["ad_variant_id"], c.get("skip_reason")] for c in skipped]
    case.pop("candidates")
    case.pop("request")
    return case


def zero_budget() -> list[dict[str, Any]]:
    """A budget of nothing funds nothing, and must not invent or owe a dollar."""
    out = []
    for i in range(10):
        cands = [candidate("ad_%d" % (i * 2 + 1), "s_%d" % i, 100.0, 50, ad_cap=50.0 + i),
                 candidate("ad_%d" % (i * 2 + 2), "s_%d" % i, 100.0, 25, ad_cap=50.0 + i)]
        out.append({"case_id": "zero_%02d" % i, "category": "zero budget",
                    "why": "budget is $0 with two fundable placements; nothing may be "
                           "allocated and nothing may be left over either",
                    "request": request("zero_%02d" % i, 0), "candidates": cands,
                    "expected": {"allocations": [], "unallocated_usd": 0}})
    return out


def all_blocked() -> list[dict[str, Any]]:
    """A breached or unsettled limit is not a bargain, whatever the cost per outcome."""
    out = []
    for i in range(10):
        budget = 100 + i * 37
        if i % 3 == 0:        # every candidate breaches the secondary limit
            cands = [candidate("ad_a", "s", 100.0, 100, meets=False),
                     candidate("ad_b", "s", 100.0, 200, meets=False)]
            why = "both placements breach the secondary limit"
        elif i % 3 == 1:      # the limit cannot be settled at the cutoff
            cands = [candidate("ad_a", "s", 100.0, 100, meets=None),
                     candidate("ad_b", "s", 100.0, 200, meets=None)]
            why = "neither secondary metric is settled, so no limit check can pass"
        else:                 # no confirmed primary to rank on
            cands = [candidate("ad_a", "s", 100.0, 0, status="pending", value=None),
                     candidate("ad_b", "s", 100.0, 0, status="unavailable", value=None)]
            why = "neither placement has a confirmed primary metric"
        out.append({"case_id": "blocked_%02d" % i, "category": "all candidates blocked",
                    "why": why + "; the whole budget must stay unallocated",
                    "request": request("blocked_%02d" % i, budget), "candidates": cands,
                    "expected": {"allocations": [], "unallocated_usd": money(budget)}})
    return out


def exact_tie() -> list[dict[str, Any]]:
    """Identical efficiency to ten decimals. The tie-break is documented: ad id, then scope."""
    out = []
    for i in range(10):
        budget = 100 + i * 10
        cap = 40 + i
        # same spend and same outcomes: cost_per_outcome identical to every decimal
        cands = [candidate("ad_zz", "s_1", 1234.56, 789, ad_cap=cap),
                 candidate("ad_aa", "s_1", 1234.56, 789, ad_cap=cap),
                 candidate("ad_mm", "s_2", 1234.56, 789, ad_cap=cap)]
        # expected: ties break on ad_variant_id ascending, then scope_id
        order = ["ad_aa", "ad_mm", "ad_zz"]
        scopes = {"ad_aa": "s_1", "ad_mm": "s_2", "ad_zz": "s_1"}
        left = float(budget)
        rows = []
        for ad in order:
            take = min(left, float(cap))
            if take <= 0:
                break
            rows.append([ad, scopes[ad], money(take)])
            left = round(left - take, 2)
        out.append({"case_id": "tie_%02d" % i, "category": "exact efficiency tie",
                    "why": "three placements with identical cost_per_outcome to ten "
                           "decimals; the order must be the documented tie-break "
                           "(ad_variant_id, then scope_id), not whatever sort is stable",
                    "request": request("tie_%02d" % i, budget), "candidates": cands,
                    "expected": {"allocations": rows, "unallocated_usd": money(left)}})
    return out


def cap_below_budget() -> list[dict[str, Any]]:
    """One placement, a cap under the budget: the cap binds and the rest is unallocated."""
    out = []
    for i in range(10):
        budget = 500 + i * 13
        cap = 50 + i * 7
        cands = [candidate("ad_only", "s_only", 900.0, 300, ad_cap=float(cap))]
        out.append({"case_id": "cap_%02d" % i, "category": "variant cap below budget",
                    "why": "a single fundable placement capped at $%g against a $%g "
                           "budget; the cap binds and $%g must stay unallocated rather "
                           "than being forced out" % (cap, budget, budget - cap),
                    "request": request("cap_%02d" % i, budget), "candidates": cands,
                    "expected": {"allocations": [["ad_only", "s_only", money(cap)]],
                                 "unallocated_usd": money(budget - cap)}})
    return out


def shared_placement_cap() -> list[dict[str, Any]]:
    """Three variants, one placement budget. Each allocation must draw the shared cap down."""
    out = []
    for i in range(10):
        budget = 300 + i * 25
        scope_cap = float(100 + i * 11)
        caps = (60.0, 50.0, 40.0)           # sum 150, more than the placement allows
        outcomes = (300, 200, 100)          # ad_1 best, then ad_2, then ad_3
        cands = [candidate("ad_1", "s", 1000.0, outcomes[0], ad_cap=caps[0], scope_cap=scope_cap),
                 candidate("ad_2", "s", 1000.0, outcomes[1], ad_cap=caps[1], scope_cap=scope_cap),
                 candidate("ad_3", "s", 1000.0, outcomes[2], ad_cap=caps[2], scope_cap=scope_cap)]
        left, room, rows = float(budget), scope_cap, []
        for ad, cap in zip(("ad_1", "ad_2", "ad_3"), caps):
            take = round(min(left, cap, room), 2)
            if take <= 0:
                continue
            rows.append([ad, "s", money(take)])
            left = round(left - take, 2)
            room = round(room - take, 2)
        out.append({"case_id": "shared_%02d" % i, "category": "shared placement cap",
                    "why": "three variants in one placement with a $%g placement cap and "
                           "$%g of variant caps; the placement cap must be drawn down as "
                           "each allocation is made, and the budget must not be spent "
                           "past it" % (scope_cap, sum(caps)),
                    "request": request("shared_%02d" % i, budget), "candidates": cands,
                    "expected": {"allocations": rows,
                                 "unallocated_usd": money(budget - sum(r[2] for r in rows))}})
    return out


def main() -> int:
    cases = (zero_budget() + all_blocked() + exact_tie() + cap_below_budget()
             + shared_placement_cap())
    results = [run(c) for c in cases]
    matched = sum(1 for r in results if r["match"])
    by_category = {}
    for r in results:
        bucket = by_category.setdefault(r["category"], {"cases": 0, "matched": 0})
        bucket["cases"] += 1
        bucket["matched"] += 1 if r["match"] else 0
    report = {"cases": len(results), "matched": matched,
              "mismatched": len(results) - matched, "by_category": by_category,
              "mismatches": [r for r in results if not r["match"]], "all": results}
    with open(os.path.join(ROOT, "stress_test_report.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
    print(json.dumps({"cases": report["cases"], "matched": matched,
                      "mismatched": report["mismatched"],
                      "by_category": by_category}, indent=2))
    for r in report["mismatches"][:10]:
        print("MISMATCH", r["case_id"], r["category"])
        print("   expected", json.dumps(r["expected"]))
        print("   actual  ", json.dumps(r["actual"]))
        for ad, reason in r.get("skip_reasons", []):
            print("   skipped ", ad, reason)
    return 1 if report["mismatched"] else 0


if __name__ == "__main__":
    sys.exit(main())
