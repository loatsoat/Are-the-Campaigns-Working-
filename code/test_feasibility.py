"""Test-cost and timing feasibility for requests that publish test prices.

Only a request that states a per-arm media price carries these fields. The cost is
both arms plus any one-time fee. The budget available for a test is what is left after
the rollout allocations -- and never reduces `unallocated_budget_usd`, which the
contract computes from the rollout allocations alone.
"""
import datetime
import re

# "A useful comparison requires at least $24 of media per arm plus a one-time $6 setup fee."
_PER_ARM = re.compile(r"\$\s*([\d,]+(?:\.\d+)?)\s*of media per arm", re.I)
_ONE_TIME_FEE = re.compile(r"one[- ]time \$\s*([\d,]+(?:\.\d+)?)\s*(?:setup|set[- ]up)?\s*fee", re.I)
_REVIEW_DATE = re.compile(r"review date|stated review|result by|by the review", re.I)

ARMS = 2  # every priced request in this dataset prices a two-arm comparison


def _money(text):
    return float(text.replace(",", ""))


def _date(value):
    try:
        return datetime.date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def scan(request):
    """Return the stated test prices, or None when the request publishes none."""
    arm = _PER_ARM.search(request["question"] or "")
    if not arm:
        return None
    fee = _ONE_TIME_FEE.search(request["question"] or "")
    per_arm = _money(arm.group(1))
    one_time = _money(fee.group(1)) if fee else 0.0
    return {
        "per_arm_usd": per_arm,
        "arms": ARMS,
        "one_time_fee_usd": one_time,
        "estimated_cost_usd": round(per_arm * ARMS + one_time, 2),
        "states_review_date": bool(_REVIEW_DATE.search(request["question"] or "")),
    }


def settle_days(secondary_window_days, reporting_lag_days):
    """Calendar days for a test arm to deliver, be measured, and be reported."""
    return int(secondary_window_days) + int(reporting_lag_days)


def assess(request, terms, allocated_usd, secondary_window_days, reporting_lag_days):
    """Cost and timing verdict for a proposed test, given the rollout already recommended."""
    budget = float(request["budget_usd"])
    available = round(budget - allocated_usd, 2)
    out = {
        "estimated_cost_usd": terms["estimated_cost_usd"],
        "cost_basis": "%d arms x $%g media per arm%s" % (
            terms["arms"], terms["per_arm_usd"],
            " plus a one-time $%g fee" % terms["one_time_fee_usd"] if terms["one_time_fee_usd"] else ""),
        "available_for_test_usd": available,
        "fits_budget": available >= terms["estimated_cost_usd"],
    }
    # fits_deadline only where the request points at a date for using the result
    deadline = _date(request.get("decision_deadline")) if terms["states_review_date"] else None
    as_of = _date(request.get("as_of"))
    if deadline and as_of:
        needed = settle_days(secondary_window_days, reporting_lag_days)
        available_days = (deadline - as_of).days
        out["fits_deadline"] = available_days >= needed
        out["timing_basis"] = ("%d day(s) from the %s cutoff to the %s review date; a test arm needs "
                               "%d (a %d-day measurement window plus %d days to report)"
                               % (available_days, request["as_of"], request["decision_deadline"],
                                  needed, int(secondary_window_days), int(reporting_lag_days)))
    return out
