"""Primary and secondary metric reconstruction from delivery-level records."""
from typing import Any
import tools

OUTCOME_STAGE = "outcome"


def _num(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def primary_metric(
        objective: str,
        spend: float,
        outcomes: float | None,
        outcome_value_usd: Any,
        incentive_cost_usd: Any,
) -> tuple[str, float | None, str]:
    """Return (name, value, unit) for the client's metric to optimise.

    An undefined metric returns None, never a guessed number: outcomes is None when
    no report is visible at the cutoff, and substituting zero there would publish a
    concrete figure (net_value of exactly -spend, or zero outcomes) for evidence that
    does not exist yet.
    """
    if objective == "cost_per_outcome":
        return "cost_per_outcome", (round(spend / outcomes, 2) if outcomes else None), "USD"
    if objective == "max_confirmed_outcomes":
        return "confirmed_outcomes", (None if outcomes is None else float(outcomes)), "count"
    if objective == "net_value":
        value = _num(outcome_value_usd)
        incentive = _num(incentive_cost_usd) or 0.0
        if value is None or outcomes is None:
            return "net_value", None, "USD"
        return "net_value", round(outcomes * (value - incentive) - spend, 2), "USD"
    raise ValueError("unknown objective %r" % objective)


def better(objective: str, a: float | None, b: float | None) -> bool:
    """True when a is a better primary value than b."""
    if a is None:
        return False
    if b is None:
        return True
    return a < b if objective == "cost_per_outcome" else a > b


def outcome_evidence(
        reports: list[dict[str, Any]],
        success_event: str,
        as_of: str,
) -> tuple[float | None, str, list[str]]:
    """Confirmed count for the client's qualifying outcome, plus the reports behind it.

    Returns (count, status, report_ids). Later reports for the same delivery supersede
    earlier ones, so a restated figure is not double counted. With nothing visible at
    the cutoff the count is None, not zero -- an unknown count must not be arithmetic.
    """
    latest, pending = {}, False
    for r in reports:
        if r["stage"] != OUTCOME_STAGE or r["event"] != success_event:
            continue
        if not tools.visible(r["reported_on"], r["settles_on"], as_of):
            if r["reported_on"] and r["reported_on"] <= as_of:
                pending = True  # reported but not settled at the cutoff
            continue
        key = r["delivery_id"]
        prev = latest.get(key)
        if prev is None or (r["reported_on"], r["report_id"]) >= (prev["reported_on"], prev["report_id"]):
            latest[key] = r
    usable = [r for r in latest.values() if r["count"] is not None]
    if not usable:
        # A report that exists but carries no number yet is "the result is still
        # expected", not "the report is missing": the contract's pending, not its
        # unavailable (dataset/output_json.md). secondary_evidence below already reads
        # it that way; this path used to disagree with it on the same evidence shape.
        return None, ("pending" if (pending or latest) else "unavailable"), []
    return (sum(r["count"] for r in usable),
            ("partial_window" if pending else "confirmed"),
            [r["report_id"] for r in usable])


def secondary_evidence(
        reports: list[dict[str, Any]],
        metric: str,
        operator: str,
        limit_pct: Any,
        as_of: str,
) -> tuple[dict[str, Any], list[str]]:
    """Rate in percent for the client's protected metric, with its limit check."""
    latest, pending = {}, False
    for r in reports:
        if r["metric"] != metric:
            continue
        if not tools.visible(r["reported_on"], r["settles_on"], as_of):
            if r["reported_on"] and r["reported_on"] <= as_of:
                pending = True
            continue
        key = r["delivery_id"]
        prev = latest.get(key)
        if prev is None or (r["reported_on"], r["report_id"]) >= (prev["reported_on"], prev["report_id"]):
            latest[key] = r
    usable = [r for r in latest.values() if r["numerator"] is not None and r["denominator"]]
    if not usable:
        return {"name": metric, "value": None, "unit": "percent",
                "status": "pending" if (pending or latest) else "unavailable",
                "operator": operator, "limit": limit_pct, "meets_limit": None}, []
    num = sum(r["numerator"] for r in usable)
    den = sum(r["denominator"] for r in usable)
    value = round(num * 100.0 / den, 2)
    meets = value <= limit_pct if operator == "<=" else value >= limit_pct
    return {"name": metric, "value": value, "unit": "percent",
            "status": "partial_window" if pending else "confirmed",
            "operator": operator, "limit": limit_pct, "meets_limit": meets,
            "numerator": num, "denominator": den}, [r["report_id"] for r in usable]
