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


# ---------------------------------------------------------------------------
# Requests whose test terms are published in ad_limits.reason, not in the text.
#
# Five requests price their test from a signed placement quote. The quote states a
# start date, the media cost, the population each arm needs and has, a per-day
# delivery rate, and the review days -- then spells out the arithmetic:
#
#   result date = start + ceil(needed per arm / per day) + review days, start = day zero
#
# Each of these cases also carries superseded quotes in the same table: a cheaper
# "provisional" one taken before the roster was deduplicated, and a roster refresh that
# is "too late to use". Either would turn an infeasible slot feasible, so the
# authoritative row is identified by the one thing only it contains -- the sentence
# stating that arithmetic. Matching on "signed" or on row order would not survive
# case_433, where the authoritative row says neither.
_RESULT_RULE = re.compile(r"[Cc]ompute the result date by adding full delivery days", re.I)
_START_ISO = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_START_WORDS = re.compile(r"(?:slot is|Start)\s+(%s)\s+(\d{1,2})\b" % "|".join(_MONTHS), re.I)
_REVIEW_DAYS = re.compile(r"[Aa]llow\s+(\w+)\s+(?:more\s+)?days?\s+after delivery", re.I)
_WORD_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
                 "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}

# One unnamed slot: "The agreed media floor is $22 for each arm", "Media is $23 per arm".
_SINGLE_COST = re.compile(r"(?:media floor is|Media is)\s*\$\s*([\d.]+)\s*(?:for each|per)\s*arm", re.I)
_SINGLE_NEED = re.compile(r"(?:must book|takes)\s+(\d+)\s+(?:distinct|unique)", re.I)
_SINGLE_AVAIL = re.compile(r"(\d+)\s+available per arm", re.I)
_SINGLE_RATE = re.compile(r"(\d+)\s+(?:assigned per arm per day|per arm each day)", re.I)
# "the experiment readout setup is $6 once" -- a setup fee that avoids the word "fee".
_SETUP_ONCE = re.compile(r"setup is \$\s*([\d.]+)\s*once", re.I)
# Named slots. The clauses appear in different orders between slots, so the sentence is
# located first and each number pulled from it separately rather than in one sequence.
_NAMED_SENTENCE = re.compile(r"(\w+) costs \$\s*([\d.]+)\s*total[^.]*\.", re.I)
_NEEDS = re.compile(r"needs\s+(\d+)", re.I)
_HAS = re.compile(r"has\s+(\d+)\s+a(?:pproved|vailable)", re.I)
_DELIVERS = re.compile(r"(?:can\s+)?deliver(?:s)?\s+(\d+)\s+per arm per day", re.I)


def _int(value):
    return _WORD_NUMBERS.get(str(value).lower()) or int(value)


def slot_terms(reasons, as_of):
    """Parse the signed test quote out of a case's ad_limits reasons.

    `reasons` is every reason string for the case. Returns the start date, review days
    and one entry per bookable slot, or None when no row states the result-date rule.
    """
    signed = next((r for r in reasons if _RESULT_RULE.search(r)), None)
    if not signed:
        return None
    review = _REVIEW_DAYS.search(signed)
    if not review:
        return None
    iso, words = _START_ISO.search(signed), _START_WORDS.search(signed)
    if iso:
        start = _date(iso.group(1))
    elif words:
        start = review_date("%s %s" % (words.group(1), words.group(2)), as_of)
    else:
        return None
    if not start:
        return None

    slots = []
    for m in _NAMED_SENTENCE.finditer(signed):
        sentence = m.group(0)
        need, avail, rate = (_NEEDS.search(sentence), _HAS.search(sentence),
                             _DELIVERS.search(sentence))
        if not (need and avail and rate):
            continue
        slots.append({"slot": m.group(1).lower(), "estimated_cost_usd": float(m.group(2)),
                      "cost_basis": "$%g total for both arms" % float(m.group(2)),
                      "needed_per_arm": int(need.group(1)),
                      "available_per_arm": int(avail.group(1)),
                      "delivered_per_arm_per_day": int(rate.group(1))})
    if not slots:
        cost, need = _SINGLE_COST.search(signed), _SINGLE_NEED.search(signed)
        avail, rate = _SINGLE_AVAIL.search(signed), _SINGLE_RATE.search(signed)
        if not (cost and need and avail and rate):
            return None
        fee = _ONE_TIME_FEE.search(signed) or _SETUP_ONCE.search(signed)
        one_time = _money(fee.group(1)) if fee else 0.0
        per_arm = float(cost.group(1))
        slots.append({
            "slot": "signed quote", "estimated_cost_usd": round(per_arm * ARMS + one_time, 2),
            "cost_basis": "%d arms x $%g media per arm%s" % (
                ARMS, per_arm, " plus a one-time $%g setup fee" % one_time if one_time else ""),
            "needed_per_arm": int(need.group(1)), "available_per_arm": int(avail.group(1)),
            "delivered_per_arm_per_day": int(rate.group(1))})
    return {"start_date": start, "review_days": _int(review.group(1)), "slots": slots}


def assess_slots(request, terms, allocated_usd):
    """Choose the largest bookable slot, or say what would have to change.

    A slot is bookable only if its population covers what both arms need, its result
    lands on or before the review date the request names, and it fits the money left
    after the rollout. "Largest" means the biggest sample per arm, which is what the
    requests ask for; among equals the cheaper slot wins.
    """
    budget = float(request["budget_usd"])
    available = round(budget - allocated_usd, 2)
    review = review_date(request.get("question"), request.get("as_of"))
    options = []
    for slot in terms["slots"]:
        days = -(-slot["needed_per_arm"] // slot["delivered_per_arm_per_day"])  # whole days up
        result = terms["start_date"] + datetime.timedelta(days=days + terms["review_days"])
        blockers = []
        if slot["available_per_arm"] < slot["needed_per_arm"]:
            blockers.append("only %d eligible people available per arm against the %d each arm "
                            "needs" % (slot["available_per_arm"], slot["needed_per_arm"]))
        timing_ok = not (review and result > review)
        if not timing_ok:
            blockers.append("the result lands %s, after the %s review"
                            % (result.isoformat(), review.isoformat()))
        if slot["estimated_cost_usd"] > available:
            blockers.append("costs $%g against $%g left after the rollout"
                            % (slot["estimated_cost_usd"], available))
        options.append(dict(slot, result_date=result.isoformat(), timing_ok=timing_ok,
                            delivery_days=days, review_days=terms["review_days"],
                            timing_basis="start %s, %d delivery day(s) for %d per arm at %d per "
                                         "day, then %d review day(s)"
                                         % (terms["start_date"].isoformat(), days,
                                            slot["needed_per_arm"],
                                            slot["delivered_per_arm_per_day"],
                                            terms["review_days"]),
                            bookable=not blockers,
                            blocked_by="; ".join(blockers) or None))

    feasible = [o for o in options if o["bookable"]]
    best = max(feasible, key=lambda o: (o["needed_per_arm"], -o["estimated_cost_usd"])) if feasible else None
    out = {
        "test_terms_source": "signed placement quote in the ad spend limits, not the request text",
        "slot_options": options,
        "available_for_test_usd": available,
        "review_date": review.isoformat() if review else None,
    }
    if best:
        out.update({"chosen_slot": best["slot"], "estimated_cost_usd": best["estimated_cost_usd"],
                    "cost_basis": best["cost_basis"], "fits_budget": True, "fits_deadline": True,
                    "timing_basis": "%s, so the result is ready %s, on or before the %s review"
                                    % (best["timing_basis"], best["result_date"],
                                       review.isoformat() if review else "stated")})
    else:
        # fits_deadline answers the timing question only. A slot blocked on money or on
        # population can still be on time, and saying otherwise reports the wrong reason.
        cheapest = min(options, key=lambda o: o["estimated_cost_usd"])
        out.update({"chosen_slot": None,
                    "estimated_cost_usd": cheapest["estimated_cost_usd"],
                    "cost_basis": cheapest["cost_basis"],
                    "fits_budget": cheapest["estimated_cost_usd"] <= available,
                    "fits_deadline": cheapest["timing_ok"],
                    "timing_basis": "%s, so the result is ready %s"
                                    % (cheapest["timing_basis"], cheapest["result_date"]),
                    "no_bookable_slot": "; ".join("%s: %s" % (o["slot"], o["blocked_by"])
                                                  for o in options),
                    "what_would_change_it": _remedy(options, review)})
    return out


def _remedy(options, review):
    """What the request asks for when nothing fits: the inventory or timing change needed."""
    parts = []
    for o in options:
        short = o["needed_per_arm"] - o["available_per_arm"]
        if short > 0:
            parts.append("%s becomes bookable with %d more eligible %s per arm"
                         % (o["slot"], short, "person" if short == 1 else "people"))
        elif review and o["result_date"] > review.isoformat():
            late = (_date(o["result_date"]) - review).days
            parts.append("%s becomes bookable if it starts %d day(s) earlier or the review moves "
                         "%d day(s) later" % (o["slot"], late, late))
    return "; ".join(parts) or "no stated change makes a slot bookable"


def selfcheck():
    """The parser must read the authoritative quote and ignore superseded rows."""
    provisional = ("Provisional accelerated quote: $19 and 28 available per arm. "
                   "The audience roster had not been deduplicated when this was quoted.")
    signed = ("Both slots attach to this general PDF version and share the same US population "
              "rules. Start February 22 and allow two more days after delivery for confirmed "
              "download and failure reports. Standard costs $28 total, needs 24 assigned users "
              "per arm, has 30 available per arm in total, and delivers 12 per arm per day. "
              "Accelerated costs $22 total, needs 16 per arm, can deliver 16 per arm per day, "
              "and has 17 available per arm. Compute the result date by adding full delivery "
              "days to the start.")
    assert slot_terms([provisional], "2026-02-20") is None, "a provisional row is not a quote"
    terms = slot_terms([provisional, signed], "2026-02-20")
    assert terms["start_date"].isoformat() == "2026-02-22", terms["start_date"]
    assert terms["review_days"] == 2, terms["review_days"]
    costs = {s["slot"]: s["estimated_cost_usd"] for s in terms["slots"]}
    assert costs == {"standard": 28.0, "accelerated": 22.0}, costs
    sizes = {s["slot"]: s["available_per_arm"] for s in terms["slots"]}
    assert sizes == {"standard": 30, "accelerated": 17}, "the $19 / 28 row must not be used"
    # the standard slot takes 2 whole delivery days plus 2 review days: 2026-02-26
    out = assess_slots({"budget_usd": "1000", "as_of": "2026-02-20",
                        "question": "Report by February 25."}, terms, 0.0)
    assert out["chosen_slot"] == "accelerated", out["chosen_slot"]
    assert [o for o in out["slot_options"] if o["slot"] == "standard"][0]["result_date"] \
        == "2026-02-26"
    print("ok")


if __name__ == "__main__":
    selfcheck()
