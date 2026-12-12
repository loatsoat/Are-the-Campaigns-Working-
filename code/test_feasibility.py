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
# A review date must be an actual date in the request. The phrase "any stated review
# date" states none -- it is the instruction to look for one -- and decision_deadline is
# not a substitute: where a request does name a review date it can fall after that
# column (case_50 reports by Jan 31 against a Jan 30 decision_deadline; case_138 settles
# by Dec 13 against Dec 11), so judging timing by decision_deadline answers the wrong
# question.
_MONTHS = ("january february march april may june july august september october "
           "november december").split()
_REVIEW_DATE = re.compile(r"\b(%s)\s+(\d{1,2})\b" % "|".join(_MONTHS), re.I)

ARMS = 2  # every priced request in this dataset prices a two-arm comparison


def _money(text):
    return float(text.replace(",", ""))


def _date(value):
    try:
        return datetime.date.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def review_date(question, as_of):
    """The date the request names for having a result, or None when it names none.

    Requests write the month and day without a year, so the year is taken from the
    cutoff and rolled forward when that would put the review before it.
    """
    m = _REVIEW_DATE.search(question or "")
    cutoff = _date(as_of)
    if not m or not cutoff:
        return None
    month = _MONTHS.index(m.group(1).lower()) + 1
    try:
        found = datetime.date(cutoff.year, month, int(m.group(2)))
    except ValueError:
        return None
    if found < cutoff:
        try:
            found = found.replace(year=cutoff.year + 1)
        except ValueError:
            return None
    return found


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
        "review_date": review_date(request.get("question"), request.get("as_of")),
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
    # fits_deadline only against a review date the request actually names. With none
    # stated the verdict is unknown, not false: decision_deadline is when the funding
    # call is due, not when the test must report.
    review = terms.get("review_date")
    as_of = _date(request.get("as_of"))
    if review and as_of:
        needed = settle_days(secondary_window_days, reporting_lag_days)
        available_days = (review - as_of).days
        out["fits_deadline"] = available_days >= needed
        out["timing_basis"] = ("%d day(s) from the %s cutoff to the %s review date stated in the "
                               "request; a test arm needs %d (a %d-day measurement window plus %d "
                               "days to report)"
                               % (available_days, request["as_of"], review.isoformat(),
                                  needed, int(secondary_window_days), int(reporting_lag_days)))
        out["review_date"] = review.isoformat()
    else:
        out["fits_deadline"] = None
        out["timing_basis"] = ("the request states no review date, so there is nothing to time the "
                               "test against; decision_deadline is when the funding decision is "
                               "due, not when the test must report")
    return out
