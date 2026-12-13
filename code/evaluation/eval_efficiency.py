"""Is the published split the best one the constraints allow, or merely a consistent one?

Every other check asks whether the plan is self-consistent: the money adds up, the caps
hold, the metrics recompute. None of them asks whether a different split of the same
budget would have served the client better. A plan can be perfectly consistent and still
leave the best placement unfunded.

This evaluator tries to beat the published plan. For each case it rebuilds the fundable
set from raw SQL -- nothing imported from the solution -- and then:

  1. ordering       no unfunded placement with room is more efficient than a funded one
  2. saturation     money is left over only when every fundable placement is at a cap
  3. frontier       the plan's projected objective equals the best a different algorithm
                    reaches on the same constraints
  4. local search   no transfer between two placements, at any of several step sizes,
                    improves the objective

Checks 3 and 4 are the ones that can fail without 1 and 2 noticing, which is why both
are here: 3 compares against a separately written optimiser, 4 looks for an improving
move without assuming any particular algorithm is right.

Efficiency is per dollar of the budget, read off what the placement has already shown:

  cost_per_outcome        outcomes per dollar of observed spend   (more is better)
  max_confirmed_outcomes  outcomes per dollar of observed spend   (more is better)
  net_value               net value per dollar of observed spend  (more is better)

That is the quantity the client's own objective is monotone in, so a plan that maximises
it for every dollar is optimal for a divisible budget and linear returns. The projected
objective reported below is the plan's budget scaled by that rate, which is a comparison
between allocations and not a forecast of outcomes.

    py -3 code/evaluation/eval_efficiency.py
    py -3 code/evaluation/eval_efficiency.py --selfcheck
"""
from typing import Any
import sqlite3
import csv
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import independent  # raw-SQL evidence; imports nothing from the planner

ROOT = os.path.dirname(independent.DATA)
TOL = 0.005
STEPS = (0.01, 1.0, 5.0, 25.0, 100.0)  # transfer sizes tried in the local search
MIN_OUTCOMES = re.compile(r"at least (\d+) confirmed outcomes", re.I)

csv.field_size_limit(10 ** 7)


def rate(objective: str, c: dict[str, Any]) -> float:
    """Objective gained per dollar allocated, from what the placement has shown."""
    spend = c["spend_usd"]
    if not spend:
        return None
    if objective == "net_value":
        return None if c["primary"]["value"] is None else c["primary"]["value"] / spend
    if c["outcomes"] is None:
        return None
    return c["outcomes"] / float(spend)


def fundable(request: dict[str, Any], candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The placements the contract allows to be funded, and why each other one is out.

    Derived from the request and the records, not from the plan: eligibility, a settled
    secondary limit, a confirmed primary, any evidence floor the request states, and a
    variant cap above zero.
    """
    floor = MIN_OUTCOMES.search(request["question"] or "")
    least = int(floor.group(1)) if floor else 0
    allowed = []
    for c in candidates:
        if c["primary"]["status"] != "confirmed" or c["primary"]["value"] is None:
            continue
        if c["secondary"]["meets_limit"] is not True:
            continue
        if (c["outcomes"] or 0) < least:
            continue
        if c["ad_cap_usd"] is not None and c["ad_cap_usd"] <= 0:
            continue
        if rate(request["objective"], c) is None:
            continue
        allowed.append(c)
    return allowed


def room(
        c: dict[str, Any],
        scope_spent: dict[str, float],
        allocated: dict[tuple[str, str], float],
        scope_credit: float = 0.0,
) -> float:
    """Dollars this placement could still take, given what is already committed.

    scope_credit is money about to be freed inside the same placement by a transfer.
    It reopens the placement's shared cap and nothing else: a variant's own ceiling does
    not move because a sibling variant gave money back. Conflating the two invents
    headroom that does not exist, which is how this file first reported ten optimal
    plans as suboptimal.
    """
    caps = []
    if c["ad_cap_usd"] is not None:
        caps.append(c["ad_cap_usd"] - allocated.get(key(c), 0.0))
    if c["scope_cap_usd"] is not None:
        caps.append(c["scope_cap_usd"] - scope_spent.get(c["scope_id"], 0.0) + scope_credit)
    return min(caps) if caps else float("inf")


def key(c: dict[str, Any]) -> tuple[str, str]:
    return (c["ad_variant_id"], c["scope_id"])


def value_of(objective: str, allowed: list[dict[str, Any]], allocated: dict[tuple[str, str], float]) -> float:
    """The objective the allocation projects: dollars times the rate they buy."""
    rates = {key(c): rate(objective, c) for c in allowed}
    return sum(amount * rates[k] for k, amount in allocated.items() if rates.get(k))


def optimise(
        request: dict[str, Any],
        allowed: list[dict[str, Any]],
) -> tuple[dict[tuple[str, str], float], float]:
    """Fill the budget best-rate first -- written here, not called from the solution.

    Independent of the planner's own ordering and tie-breaks. For a divisible budget and
    a linear objective this is the exact optimum, which is what makes it a usable
    frontier to compare the published plan against.
    """
    budget = float(request["budget_usd"] or 0)
    objective = request["objective"]
    order = sorted(allowed, key=lambda c: (-rate(objective, c), c["ad_variant_id"],
                                           c["scope_id"]))
    allocated, scope_spent, left = {}, {}, budget
    for c in order:
        if left <= 0:
            break
        take = min(left, room(c, scope_spent, allocated))
        if take <= 0:
            continue
        take = round(take, 2)
        allocated[key(c)] = allocated.get(key(c), 0.0) + take
        scope_spent[c["scope_id"]] = scope_spent.get(c["scope_id"], 0.0) + take
        left = round(left - take, 2)
    return allocated, round(left, 2)


def improve(
        request: dict[str, Any],
        allowed: list[dict[str, Any]],
        allocated: dict[tuple[str, str], float],
) -> str | None:
    """Any transfer between two placements that raises the objective, or None.

    Assumes nothing about how the plan was built: it tries moving money out of each
    funded placement into each other feasible one, at several step sizes, and reports
    the first move that pays.
    """
    objective = request["objective"]
    rates = {key(c): rate(objective, c) for c in allowed}
    scope_spent = {}
    for c in allowed:
        amount = allocated.get(key(c), 0.0)
        if amount:
            scope_spent[c["scope_id"]] = scope_spent.get(c["scope_id"], 0.0) + amount
    for src in allowed:
        held = allocated.get(key(src), 0.0)
        if held <= 0:
            continue
        for dst in allowed:
            if key(dst) == key(src) or rates[key(dst)] <= rates[key(src)] + 1e-12:
                continue
            # money leaving the same placement reopens that placement's shared cap,
            # but never the destination variant's own ceiling
            headroom = room(dst, scope_spent, allocated,
                            scope_credit=held if dst["scope_id"] == src["scope_id"] else 0.0)
            for step in STEPS:
                move = min(step, held, headroom)
                if move <= 0:
                    continue
                gain = move * (rates[key(dst)] - rates[key(src)])
                if gain > TOL:
                    return {"from": "%s/%s" % key(src), "to": "%s/%s" % key(dst),
                            "move_usd": round(move, 2), "objective_gain": round(gain, 4)}
    return None


def check(con: sqlite3.Connection, request: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
    """Verdict for one case: optimal, suboptimal with the better move, or declined."""
    case = request["case_id"]
    objective = request["objective"]
    budget = float(request["budget_usd"] or 0)
    allocations = json.loads(row["allocations_json"] or "[]")
    unallocated = float(row["unallocated_budget_usd"] or 0)

    if independent.RESERVATION in (request["question"] or ""):
        return {"case_id": case, "verdict": "declined",
                "why": "a full-budget reservation is a choice between whole alternatives, "
                       "not a split of the budget, so there is no frontier to compare"}

    candidates, _limits, _scopes = independent.candidates(con, request, request["as_of"])
    allowed = fundable(request, candidates)
    plan = {}
    for a in allocations:
        k = (a.get("ad_variant_id"), (a.get("scope") or {}).get("scope_id"))
        plan[k] = plan.get(k, 0.0) + float(a.get("allocation_usd") or 0)

    unknown = [k for k in plan if k not in {key(c) for c in allowed}]
    if unknown:
        return {"case_id": case, "verdict": "suboptimal",
                "fault": "funded a placement the records do not allow: %s"
                         % ", ".join("%s/%s" % k for k in sorted(unknown))}

    rates = {key(c): rate(objective, c) for c in allowed}
    faults = []

    # 0. the plan has to be feasible before being compared to anything. Without this an
    # over-cap allocation can "beat" the frontier on paper, which would turn a cap
    # violation into a passing verdict here.
    by_pair = {key(c): c for c in allowed}
    spent_by_scope = {}
    for k, amount in plan.items():
        spent_by_scope[k[1]] = spent_by_scope.get(k[1], 0.0) + amount
        cap = by_pair[k]["ad_cap_usd"]
        if cap is not None and amount > cap + TOL:
            faults.append("%s/%s is allocated $%g against its own $%g ceiling"
                          % (k + (amount, cap)))
    for scope_id, amount in spent_by_scope.items():
        caps = [c["scope_cap_usd"] for c in allowed if c["scope_id"] == scope_id
                and c["scope_cap_usd"] is not None]
        if caps and amount > min(caps) + TOL:
            faults.append("%s is allocated $%g against its $%g placement cap"
                          % (scope_id, amount, min(caps)))
    committed = round(sum(plan.values()), 2)
    if committed - budget > TOL:
        faults.append("$%g allocated against a $%g budget" % (committed, budget))

    # 1. ordering: an unfunded placement with room must not beat a funded one
    scope_spent = {}
    for c in allowed:
        amount = plan.get(key(c), 0.0)
        if amount:
            scope_spent[c["scope_id"]] = scope_spent.get(c["scope_id"], 0.0) + amount
    for c in allowed:
        if plan.get(key(c), 0.0) > 0 or room(c, scope_spent, plan) <= 0:
            continue
        beaten = [key(f) for f in allowed if plan.get(key(f), 0.0) > 0
                  and rates[key(f)] + 1e-12 < rates[key(c)]]
        if beaten:
            faults.append("%s/%s is unfunded at %.6f per dollar while %s is funded at a "
                          "worse rate" % (key(c) + (rates[key(c)],),
                                          ", ".join("%s/%s" % b for b in beaten)))

    # 2. saturation: money left over only when every fundable placement is capped out
    if unallocated > TOL:
        with_room = ["%s/%s" % key(c) for c in allowed if room(c, scope_spent, plan) > TOL]
        if with_room:
            faults.append("$%g left unallocated while %s still had room"
                          % (unallocated, ", ".join(with_room)))

    # 3. frontier: the plan must reach what a separately written optimiser reaches
    best, best_left = optimise(request, allowed)
    plan_value = value_of(objective, allowed, plan)
    best_value = value_of(objective, allowed, best)
    if best_value - plan_value > TOL:
        faults.append("the plan projects %.4f of %s per the budget where a best-rate-first "
                      "fill of the same constraints reaches %.4f"
                      % (plan_value, objective, best_value))

    # 4. local search: an improving transfer, found without assuming any algorithm
    move = improve(request, allowed, plan)
    if move:
        faults.append("moving $%g from %s to %s gains %.4f"
                      % (move["move_usd"], move["from"], move["to"],
                         move["objective_gain"]))

    out = {"case_id": case, "objective": objective, "budget_usd": budget,
           "fundable": len(allowed), "funded": sum(1 for v in plan.values() if v > 0),
           "plan_objective": round(plan_value, 4),
           "frontier_objective": round(best_value, 4),
           "unallocated_usd": unallocated,
           "frontier_unallocated_usd": best_left}
    out["verdict"] = "suboptimal" if faults else "optimal"
    if faults:
        out["faults"] = faults
        out["frontier_allocation"] = {"%s/%s" % k: round(v, 2) for k, v in sorted(best.items())}
    return out


def main() -> int:
    con = independent.connect()
    with open(os.path.join(independent.DATA, "marketing_requests.csv"), newline="",
              encoding="utf-8") as fh:
        requests = list(csv.DictReader(fh))
    with open(os.path.join(ROOT, "output.csv"), newline="", encoding="utf-8") as fh:
        rows = {r["case_id"]: r for r in csv.DictReader(fh)}

    results = []
    for request in requests:
        row = rows.get(request["case_id"])
        if row is None:
            results.append({"case_id": request["case_id"], "verdict": "missing",
                            "why": "no row for this case in the submission"})
            continue
        results.append(check(con, request, row))

    counts = {}
    for r in results:
        counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
    report = {"cases": len(results), "verdicts": counts,
              "suboptimal_cases": [r for r in results if r["verdict"] == "suboptimal"],
              "declined_cases": [r for r in results if r["verdict"] == "declined"],
              "all": results}
    with open(os.path.join(ROOT, "efficiency_report.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
    print(json.dumps({"cases": report["cases"], "verdicts": counts}, indent=2))
    for r in report["suboptimal_cases"][:10]:
        print(r["case_id"], "|", "; ".join(r.get("faults", [r.get("fault", "")])))
    return 1 if counts.get("suboptimal") else 0


def selfcheck() -> None:
    """Prove each check fires, on hand-built cases with a known right answer."""
    def cand(ad: str, scope: str, spend: float, outcomes: float | None,
             cap: float | None = None, scope_cap: float | None = None,
             value: float = 1.0) -> dict[str, Any]:
        return {"ad_variant_id": ad, "scope_id": scope, "spend_usd": spend,
                "outcomes": outcomes, "ad_cap_usd": cap, "scope_cap_usd": scope_cap,
                "primary": {"name": "cost_per_outcome", "value": value,
                            "status": "confirmed"},
                "secondary": {"meets_limit": True}, "contribution_usd": None}

    # two placements, the second twice as efficient, $100 to spend and $60 of room in it
    good = cand("ad_1", "s1", 100.0, 10, cap=100.0, scope_cap=100.0)   # 0.10 per dollar
    better = cand("ad_2", "s2", 100.0, 20, cap=60.0, scope_cap=60.0)   # 0.20 per dollar
    req = {"case_id": "t1", "objective": "cost_per_outcome", "budget_usd": "100",
           "question": "", "as_of": "2026-01-01"}
    allowed = [good, better]

    best, left = optimise(req, allowed)
    assert best == {("ad_2", "s2"): 60.0, ("ad_1", "s1"): 40.0}, best
    assert left == 0.0, left
    assert abs(value_of("cost_per_outcome", allowed, best) - (60 * 0.2 + 40 * 0.1)) < 1e-9

    # the inverted plan: everything into the worse placement
    inverted = {("ad_1", "s1"): 100.0}
    move = improve(req, allowed, inverted)
    assert move and move["to"] == "ad_2/s2", move
    assert move["objective_gain"] > 0, move
    assert value_of("cost_per_outcome", allowed, inverted) < \
        value_of("cost_per_outcome", allowed, best), "the frontier must beat an inversion"

    # the right plan has no improving move left
    assert improve(req, allowed, best) is None, "the optimum must be a local optimum too"

    # a placement with no confirmed primary is not fundable, whatever its rate
    unproven = cand("ad_3", "s3", 10.0, 50)
    unproven["primary"]["status"] = "pending"
    assert fundable(req, [unproven]) == [], "pending evidence cannot be funded"
    breached = cand("ad_4", "s4", 10.0, 50)
    breached["secondary"]["meets_limit"] = False
    assert fundable(req, [breached]) == [], "a breached limit cannot be funded"
    floor_req = dict(req, question="Require at least 9 confirmed outcomes before funding.")
    assert fundable(floor_req, [cand("ad_5", "s5", 10.0, 8)]) == [], \
        "an evidence floor the request states is binding"
    assert len(fundable(floor_req, [cand("ad_6", "s6", 10.0, 9)])) == 1

    # two variants sharing one placement, the better one already at its own ceiling.
    # Giving money back to the placement must not be read as room in that variant.
    worse = cand("ad_9", "s9", 1453.08, 108, cap=150.0, scope_cap=160.0)   # 0.0743
    capped = cand("ad_10", "s9", 1453.08, 156, cap=71.0, scope_cap=160.0)  # 0.1074
    pair = [worse, capped]
    req2 = dict(req, budget_usd="160", objective="max_confirmed_outcomes")
    correct = {("ad_10", "s9"): 71.0, ("ad_9", "s9"): 89.0}
    assert optimise(req2, pair)[0] == correct, optimise(req2, pair)[0]
    assert improve(req2, pair, correct) is None, \
        "the capped variant has no room left, however much its neighbour gives back"

    # net_value ranks per dollar of observed spend, not by the raw figure
    big = cand("ad_7", "s7", 1000.0, 10, value=200.0)   # 0.2 per dollar
    small = cand("ad_8", "s8", 10.0, 10, value=20.0)    # 2.0 per dollar
    assert rate("net_value", small) > rate("net_value", big), \
        "a smaller placement can be the better buy per dollar"
    print("efficiency selfcheck ok")


if __name__ == "__main__":
    if "--selfcheck" in sys.argv:
        selfcheck()
    else:
        sys.exit(main())
