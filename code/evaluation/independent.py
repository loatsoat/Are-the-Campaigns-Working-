"""Evidence rebuilt from raw SQL, with nothing imported from the planner.

The evaluator used to call plan.build_candidates, so a bug in that function reproduced
on both sides and the check could not see it. That is not hypothetical: outcome reports
that were neither settled nor visible at the cutoff were scored as zero, and every check
agreed, because every check asked the same function.

Everything here is derived from the SQLite files directly. Where this module and the
planner disagree, the disagreement is the finding -- this side is not tuned to match.

Deliberate differences from eval_independent.py's primitives, which are stricter: that
script skips a case whenever any delivery lacks a visible report, which is right for a
spot-check and wrong for a checker that must produce a verdict for all 500 cases. Here a
placement is scored on the reports that are visible, and `partial_window` records that
some report was in flight. Both rules refuse to turn an unknown into a number.
"""
from collections.abc import Sequence
from typing import Any
import datetime
import os
import re
import sqlite3

HERE = os.path.dirname(os.path.abspath(__file__))

# duplicated from eval_independent.py on purpose: this module must not import the
# planner, and sharing a path helper with it would make one typo move both sides
for _base in (os.path.dirname(os.path.dirname(HERE)), os.path.dirname(HERE), os.getcwd()):
    if os.path.isdir(os.path.join(_base, "dataset")):
        DATA = os.path.join(_base, "dataset")
        break
else:
    DATA = os.path.join(os.path.dirname(os.path.dirname(HERE)), "dataset")

DBS = ("case_scopes", "delivery_report", "outcome_reports", "secondary_reports",
       "ads", "ad_limits", "ab_tests")
DESIGN_ARMS = 2  # the two arms of the design the solution proposes, used only as a last resort
RE_STATED_ARMS = re.compile(r"\b(two|three|four|five|\d+)[- ]arm\b|\b(two|three|four|five|\d+)\s+arms\b", re.I)
ARM_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5}
OUTCOME_STAGE = "outcome"
RESERVATION = "full-budget alternatives"

RE_INLINE = re.compile(r"\$([0-9]+(?:\.[0-9]+)?)[^$]*?\bfor (ad_\d+)", re.I)
RE_LIMIT_VALUE = re.compile(r"[Cc]ontribution is \$([0-9]+(?:\.[0-9]+)?) per qualifying")
RE_PER_ARM = re.compile(r"\$\s*([\d,]+(?:\.\d+)?)\s*of media per arm", re.I)
RE_FEE = re.compile(r"one[- ]time \$\s*([\d,]+(?:\.\d+)?)\s*(?:setup|set[- ]up)?\s*fee", re.I)
MONTHS = ("january february march april may june july august september october "
          "november december").split()
RE_REVIEW = re.compile(r"\b(%s)\s+(\d{1,2})\b" % "|".join(MONTHS), re.I)


def connect() -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    for name in DBS:
        con.execute("ATTACH ? AS %s" % name, (os.path.join(DATA, name + ".sqlite"),))
    con.row_factory = sqlite3.Row
    return con


def _rows(con: sqlite3.Connection, sql: str, args: Sequence[Any] = ()) -> list[dict[str, Any]]:
    return [dict(r) for r in con.execute(sql, tuple(args))]


def _f(value: Any, default: float | None = None) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def visible(reported_on: str | None, settles_on: str | None, as_of: str) -> bool:
    """A record is evidence only once reported and settled, both by the cutoff."""
    if not reported_on or reported_on > as_of:
        return False
    return not settles_on or settles_on <= as_of


def review_date(question: str | None, as_of: str | None) -> str | None:
    """The date the request names for a result, or None when it names none.

    No table carries this: the date is written in the request's own prose, and the
    requests CSV is the source. Independence here means parsing it again rather than
    asking the planner -- and refusing to fall back to decision_deadline, which is a
    different date and in three cases an earlier one.
    """
    found = RE_REVIEW.search(question or "")
    try:
        cutoff = datetime.date.fromisoformat(as_of)
    except (TypeError, ValueError):
        return None
    if not found:
        return None
    try:
        day = datetime.date(cutoff.year, MONTHS.index(found.group(1).lower()) + 1,
                            int(found.group(2)))
    except ValueError:
        return None
    if day < cutoff:
        try:
            day = day.replace(year=cutoff.year + 1)
        except ValueError:
            return None
    return day


def arm_count(
        con: sqlite3.Connection,
        request: dict[str, Any],
        delivery_ids: Sequence[str],
) -> tuple[int, str]:
    """How many arms a test is priced for, re-derived here from the records.

    A per-arm price says the money is charged per arm and nothing about how many there
    are, so a hardcoded multiplier would price a design nobody stated. Strongest
    evidence first: a count the request states, then the arm count of this campaign's
    own comparisons visible at the cutoff, then the proposed design's own arms.
    """
    found = RE_STATED_ARMS.search(request.get("question") or "")
    if found:
        word = (found.group(1) or found.group(2)).lower()
        said = ARM_WORDS.get(word)
        if said is None:
            try:
                said = int(word)
            except ValueError:
                said = None
        if said and said >= 2:
            return said, "stated in the request"
    sizes = {len(arms) for arms in ab_arms(con, delivery_ids, request["as_of"]).values()
             if len(arms) >= 2}
    if sizes:
        return max(sizes), "this campaign's completed comparisons"
    return DESIGN_ARMS, "the proposed design's own arms"


def test_price(request: dict[str, Any], arms: int = DESIGN_ARMS) -> dict[str, Any] | None:
    """The per-arm media price the request text publishes, or None."""
    arm = RE_PER_ARM.search(request["question"] or "")
    if not arm:
        return None
    fee = RE_FEE.search(request["question"] or "")
    per_arm = float(arm.group(1).replace(",", ""))
    one_time = float(fee.group(1).replace(",", "")) if fee else 0.0
    return {"per_arm_usd": per_arm, "arms": arms, "one_time_fee_usd": one_time,
            "estimated_cost_usd": round(per_arm * arms + one_time, 2)}


def scopes(con: sqlite3.Connection, case_id: str) -> list[dict[str, Any]]:
    return _rows(con, "SELECT scope_id, eligible, max_spend_usd FROM case_scopes.case_scopes "
                      "WHERE case_id = ? ORDER BY scope_id", (case_id,))


def ad_limits(con: sqlite3.Connection, scope_ids: Sequence[str], as_of: str) -> list[dict[str, Any]]:
    if not scope_ids:
        return []
    marks = ",".join("?" * len(scope_ids))
    return _rows(con, "SELECT * FROM ad_limits.ad_limits WHERE scope_id IN (%s) "
                      "AND effective_on <= ? AND reported_on <= ? ORDER BY limit_id" % marks,
                 list(scope_ids) + [as_of, as_of])


def ab_arms(con: sqlite3.Connection, delivery_ids: Sequence[str], as_of: str) -> dict[str, Any]:
    """{comparison_id: {arm_id}} for comparisons reported by the cutoff."""
    if not delivery_ids:
        return {}
    marks = ",".join("?" * len(delivery_ids))
    ids = [r["comparison_id"] for r in _rows(
        con, "SELECT DISTINCT comparison_id FROM ab_tests.ab_tests WHERE delivery_id IN (%s) "
             "AND reported_on <= ?" % marks, list(delivery_ids) + [as_of])]
    if not ids:
        return {}
    out = {}
    for r in _rows(con, "SELECT comparison_id, arm_id FROM ab_tests.ab_tests "
                        "WHERE comparison_id IN (%s)" % ",".join("?" * len(ids)), ids):
        out.setdefault(r["comparison_id"], set()).add(r["arm_id"])
    return out


def _latest(reports: list[dict[str, Any]], as_of: str) -> tuple[dict[str, Any], bool]:
    """One winner per delivery: the newest visible report, ties broken by report_id.

    Returns (winners, pending). pending is True when some report was filed by the cutoff
    but had not settled -- evidence in flight, which is not the same as no evidence.
    """
    best, pending = {}, False
    for r in reports:
        if not visible(r["reported_on"], r["settles_on"], as_of):
            if r["reported_on"] and r["reported_on"] <= as_of:
                pending = True
            continue
        prev = best.get(r["delivery_id"])
        if prev is None or (r["reported_on"], r["report_id"]) >= (prev["reported_on"],
                                                                  prev["report_id"]):
            best[r["delivery_id"]] = r
    return best, pending


def _outcomes(
        con: sqlite3.Connection,
        ids: Sequence[str],
        event: str,
        as_of: str,
) -> tuple[float | None, str]:
    """(count, status, report_ids). An unknown count stays None: it is never zero."""
    marks = ",".join("?" * len(ids))
    reports = _rows(con, "SELECT report_id, delivery_id, count, reported_on, settles_on "
                         "FROM outcome_reports.outcome_reports WHERE delivery_id IN (%s) "
                         "AND event = ? AND stage = ?" % marks,
                    list(ids) + [event, OUTCOME_STAGE])
    best, pending = _latest(reports, as_of)
    usable = [r for r in best.values() if r["count"] is not None]
    if not usable:
        # pending covers a report that exists without a number yet: the contract's
        # "still expected". unavailable is for a missing report or a zero denominator.
        return None, ("pending" if (pending or best) else "unavailable"), []
    return (sum(r["count"] for r in usable), "partial_window" if pending else "confirmed",
            [r["report_id"] for r in usable])


def _secondary(
        con: sqlite3.Connection,
        ids: Sequence[str],
        metric: str,
        operator: str,
        limit_pct: Any,
        as_of: str,
) -> dict[str, Any]:
    marks = ",".join("?" * len(ids))
    reports = _rows(con, "SELECT report_id, delivery_id, numerator, denominator, reported_on, "
                         "settles_on FROM secondary_reports.secondary_reports "
                         "WHERE delivery_id IN (%s) AND metric = ?" % marks,
                    list(ids) + [metric])
    best, pending = _latest(reports, as_of)
    usable = [r for r in best.values() if r["numerator"] is not None and r["denominator"]]
    if not usable:
        return {"name": metric, "value": None, "unit": "percent",
                "status": "pending" if (pending or best) else "unavailable",
                "operator": operator, "limit": limit_pct, "meets_limit": None}, []
    num = sum(r["numerator"] for r in usable)
    den = sum(r["denominator"] for r in usable)
    value = round(num * 100.0 / den, 2)
    meets = None if limit_pct is None else (value <= limit_pct if operator == "<="
                                            else value >= limit_pct)
    return {"name": metric, "value": value, "unit": "percent",
            "status": "partial_window" if pending else "confirmed", "operator": operator,
            "limit": limit_pct, "meets_limit": meets, "numerator": num,
            "denominator": den}, [r["report_id"] for r in usable]


def _primary(
        objective: str,
        spend: float,
        count: float | None,
        contribution: Any,
        incentive: Any,
) -> tuple[str, float | None, str]:
    """The client's headline metric, or None where the evidence does not define it.

    Zero is not a stand-in for unknown: with no visible outcome count, net_value would
    otherwise publish exactly -spend as if it had been measured.
    """
    if objective == "cost_per_outcome":
        return "cost_per_outcome", (round(spend / count, 2) if count else None), "USD"
    if objective == "max_confirmed_outcomes":
        return "confirmed_outcomes", (None if count is None else float(count)), "count"
    value, fee = _f(contribution), _f(incentive, 0.0) or 0.0
    if value is None or count is None:
        return "net_value", None, "USD"
    return "net_value", round(count * (value - fee) - spend, 2), "USD"


def contribution_terms(request: dict[str, Any], limits: list[dict[str, Any]]) -> dict[str, Any]:
    """Signed contribution per qualifying unit, by ad, from wherever it is published."""
    terms = {}
    for limit in limits:
        hit = RE_LIMIT_VALUE.search(limit["reason"] or "")
        if hit:
            terms[limit["ad_id"]] = float(hit.group(1))
    for amount, ad_id in RE_INLINE.findall(request["question"] or ""):
        terms.setdefault(ad_id, float(amount))
    return terms


def candidates(
        con: sqlite3.Connection,
        request: dict[str, Any],
        as_of: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """One candidate per (client ad, eligible placement) that delivered by the cutoff."""
    rows = scopes(con, request["case_id"])
    by_id = {s["scope_id"]: s for s in rows}
    eligible = [s["scope_id"] for s in rows if s["eligible"]]
    limits = ad_limits(con, eligible, as_of)
    if not eligible:
        return [], limits, rows
    marks = ",".join("?" * len(eligible))
    # the client's own ads only: peer ads are benchmark evidence, never fundable
    delivered = _rows(
        con, "SELECT d.delivery_id, d.ad_id, d.scope_id, d.spend_usd "
             "FROM delivery_report.delivery_report d JOIN ads.ads a ON a.ad_id = d.ad_id "
             "WHERE d.scope_id IN (%s) AND d.delivery_date <= ? AND a.campaign_id = ? "
             "AND a.ad_source = 'campaign' ORDER BY d.delivery_id" % marks,
        list(eligible) + [as_of, request["campaign_id"]])

    groups = {}
    for d in delivered:
        groups.setdefault((d["ad_id"], d["scope_id"]), []).append(d)

    terms = contribution_terms(request, limits)
    limit_pct = _f(request["secondary_limit_pct"])
    out = []
    for (ad_id, scope_id), rows_ in sorted(groups.items()):
        ids = [d["delivery_id"] for d in rows_]
        spend = round(sum(d["spend_usd"] or 0.0 for d in rows_), 2)
        count, status, outcome_refs = _outcomes(con, ids, request["success_event"], as_of)
        name, value, unit = _primary(request["objective"], spend, count,
                                     terms.get(ad_id, request["outcome_value_usd"]),
                                     request["incentive_cost_usd"])
        if value is None and status == "confirmed":
            status = "unavailable"
        sec, sec_refs = _secondary(con, ids, request["secondary_metric"],
                                   request["secondary_operator"], limit_pct, as_of)
        caps = [l["max_spend_usd"] for l in limits if l["scope_id"] == scope_id
                and l["ad_id"] == ad_id and l["max_spend_usd"] is not None]
        out.append({
            "ad_variant_id": ad_id, "scope_id": scope_id, "delivery_ids": ids,
            "spend_usd": spend, "outcomes": count,
            "primary": {"name": name, "value": value, "unit": unit, "status": status},
            "secondary": sec, "ad_cap_usd": min(caps) if caps else None,
            "contribution_usd": terms.get(ad_id),
            "scope_cap_usd": by_id[scope_id].get("max_spend_usd"),
            "evidence": outcome_refs + sec_refs,
        })
    return out, limits, rows


def apply_reservation(request: dict[str, Any], cands: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Project a full-budget reservation by the arithmetic the request states."""
    incentive = _f(request["incentive_cost_usd"], 0.0) or 0.0
    budget = _f(request["budget_usd"], 0.0) or 0.0
    for c in cands:
        price = c["ad_cap_usd"] if c["ad_cap_usd"] is not None else budget
        value = c["contribution_usd"]
        if value is None or not c["spend_usd"] or c["primary"]["status"] != "confirmed":
            c["primary"] = dict(c["primary"], value=None, status="unavailable")
            continue
        projected = int(price * c["outcomes"] / c["spend_usd"])  # whole outcomes, rounded down
        c["reservation_price_usd"] = price
        c["projected_outcomes"] = projected
        c["primary"] = {"name": "net_value", "unit": "USD", "status": "projected",
                        "value": round(projected * (value - incentive) - price, 2)}
    return cands


def selfcheck() -> None:
    """Prove the visibility and restatement rules without touching the dataset."""
    def row(did: str, rid: str, reported: str, settles: str | None, count: float) -> dict[str, Any]:
        return {"delivery_id": did, "report_id": rid, "reported_on": reported,
                "settles_on": settles, "count": count}

    rows = [row("d1", "r1", "2026-06-14", "2026-06-21", None),
            row("d1", "r2", "2026-06-22", None, 21)]
    best, pending = _latest(rows, "2026-06-17")
    assert best == {} and pending is True, "reported but unsettled is in flight, not evidence"
    best, _ = _latest(rows, "2026-06-30")
    assert best["d1"]["count"] == 21, "the latest visible report supersedes"
    best, _ = _latest([row("d1", "r1", "2026-06-01", None, 5),
                       row("d1", "r2", "2026-06-01", None, 9)], "2026-06-10")
    assert best["d1"]["count"] == 9, "a same-day restatement breaks the tie by report_id"

    assert _primary("net_value", 94.21, None, 12.0, 0.0)[1] is None, \
        "no visible count must not publish -spend as a measured figure"
    assert _primary("cost_per_outcome", 100.0, 0, None, None)[1] is None, \
        "zero outcomes does not divide"
    assert _primary("max_confirmed_outcomes", 10.0, 3, None, None)[1] == 3.0

    assert review_date("Report by January 31.", "2026-01-20") == datetime.date(2026, 1, 31)
    assert review_date("Report by January 5.", "2026-12-20") == datetime.date(2027, 1, 5), \
        "a month already past rolls into the next year"
    assert review_date("any stated review date", "2026-01-20") is None, \
        "the instruction to look for a date states no date"
    print("independent selfcheck ok")


if __name__ == "__main__":
    selfcheck()
