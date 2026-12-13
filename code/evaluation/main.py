"""Evaluator: five deterministic checks over the submitted plans, plus per-case verdicts.

Usage:
    py -3 code/evaluation/main.py                  # evaluates output.csv
    py -3 code/evaluation/main.py --submission sample_run.csv --requests dataset/sample_marketing_requests.csv
"""
from collections.abc import Sequence
from typing import Any
import sqlite3
import argparse
import csv
import datetime
import re
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# Nothing from the planner is imported here, by design: the evaluator used to call
# plan.build_candidates, so a bug in it reproduced on both sides and no check could see
# it. independent.py rebuilds the same evidence from raw SQL.
import independent

ROOT = os.path.dirname(independent.DATA)

csv.field_size_limit(10 ** 7)

TOL = 0.005  # float comparison tolerance

COLUMNS = ["case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json",
           "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale"]
CHECKS = ["budget_balance", "constraint_compliance", "evidence_backing",
          "comparison_validity", "completeness", "test_feasibility"]


def _f(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


# The slot family states its test terms in an ad_limits reason rather than in the request
# text. The arithmetic is re-derived here from the quote's own words -- deliberately with
# this module's own regexes, so a parser bug in test_feasibility cannot pass both sides.
_QUOTE_ROW = re.compile(r"result date by adding full delivery days", re.I)
_QUOTE_START = re.compile(r"(\d{4}-\d{2}-\d{2})|(?:slot is|Start)\s+([A-Z][a-z]+)\s+(\d{1,2})\b")
_QUOTE_REVIEW = re.compile(r"[Aa]llow\s+(\w+)\s+(?:more\s+)?days?\s+after delivery")
# Prices come in two shapes and only two: a named slot quoted as a total for both arms,
# or a per-arm media floor that doubles, with a setup fee stated once or ruled out.
_QUOTE_TOTAL = re.compile(r"(\w+) costs \$\s*([\d.]+)\s*total", re.I)
_QUOTE_PER_ARM = re.compile(r"\$\s*([\d.]+)\s*(?:for each|per)\s+arm", re.I)
_QUOTE_SETUP = re.compile(r"setup (?:is|charge of)\s*\$\s*([\d.]+)\s*once", re.I)
_QUOTE_NO_SETUP = re.compile(r"no setup charge", re.I)
_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
          "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}


def _quote_terms(reasons: Sequence[str], as_of: str) -> tuple[str | None, str | None, int | None]:
    """Start date and review days from the authoritative quote, or None if there is none."""
    row = next((r for r in reasons if _QUOTE_ROW.search(r)), None)
    if not row:
        return None
    review = _QUOTE_REVIEW.search(row)
    start = _QUOTE_START.search(row)
    if not (review and start):
        return None
    if start.group(1):
        day = datetime.date(*[int(x) for x in start.group(1).split("-")])
    else:
        month = ["january", "february", "march", "april", "may", "june", "july", "august",
                 "september", "october", "november", "december"].index(start.group(2).lower()) + 1
        year = int(as_of[:4])
        day = datetime.date(year, month, int(start.group(3)))
        if day < datetime.date(*[int(x) for x in as_of.split("-")]):
            day = datetime.date(year + 1, month, int(start.group(3)))
    days = _WORDS.get(review.group(1).lower())
    if days is None:
        try:
            days = int(review.group(1))
        except ValueError:
            return None
    return row, day, days


def _quote_prices(row: dict[str, Any], arms: int) -> dict[str, float]:
    """{slot name: the only price the quote's own words allow}, or None if it states none.

    This is exact arithmetic, not a plausibility test: a figure that merely happens to
    combine from the numbers in the row is wrong if the row's phrasing does not build it
    that way.
    """
    totals = {name.lower(): float(amount) for name, amount in _QUOTE_TOTAL.findall(row)}
    if totals:
        return totals
    media = _QUOTE_PER_ARM.search(row)
    if not media:
        return None
    setup = _QUOTE_SETUP.search(row)
    if setup:
        fee = float(setup.group(1))
    elif _QUOTE_NO_SETUP.search(row):
        fee = 0.0
    else:
        return None  # a per-arm floor with the fee neither stated nor ruled out
    return {"signed quote": round(float(media.group(1)) * arms + fee, 2)}



def _check_slots(
        carriers: Sequence[str],
        reasons: Sequence[str],
        request: dict[str, Any],
        available: float,
        unallocated: float,
        arms: int,
        arms_basis: str | None,
) -> list[str]:
    """Verdicts for a slot-quote case: arithmetic, each verdict, and the budget invariant."""
    quote = _quote_terms(reasons, request["as_of"])
    if quote is None:
        return ["test cost fields reported for a case whose ad spend limits publish no test quote"]
    row, start, review_days = quote
    prices = _quote_prices(row, arms)
    review = independent.review_date(request.get("question"), request.get("as_of"))
    faults = []
    for c in carriers:
        options = c.get("slot_options") or []
        if not options:
            faults.append("a slot-quote test reports no slot options to justify its cost")
        for o in options:
            need, rate = o.get("needed_per_arm"), o.get("delivered_per_arm_per_day")
            if not (isinstance(need, int) and isinstance(rate, int) and rate > 0):
                faults.append("slot %r states no usable population or delivery rate" % o.get("slot"))
                continue
            want = start + datetime.timedelta(days=-(-need // rate) + review_days)
            if o.get("result_date") != want.isoformat():
                faults.append("slot %r reports result_date %s, the quote gives %s"
                              % (o.get("slot"), o.get("result_date"), want.isoformat()))
            if o.get("timing_ok") is not (not (review and want > review)):
                faults.append("slot %r reports timing_ok %r against a %s review"
                              % (o.get("slot"), o.get("timing_ok"), review))
            cost = _f(o.get("estimated_cost_usd"), -1)
            if prices is None:
                faults.append("slot %r reports a price but the authoritative quote states "
                              "none in a form that can be re-derived" % o.get("slot"))
            elif o.get("slot") not in prices:
                faults.append("slot %r is not a slot the authoritative quote prices (it prices "
                              "%s)" % (o.get("slot"), ", ".join(sorted(prices))))
            elif abs(cost - prices[o["slot"]]) > TOL:
                faults.append("slot %r prices at $%g, the quote gives $%g"
                              % (o["slot"], cost, prices[o["slot"]]))
            bookable = (o.get("available_per_arm", -1) >= need and o.get("timing_ok") is True
                        and cost <= available)
            if o.get("bookable") is not bookable:
                faults.append("slot %r reports bookable %r" % (o.get("slot"), o.get("bookable")))
        if c.get("arm_count") not in (None, arms):
            faults.append("prices %r arms where the records support %d (%s)"
                          % (c.get("arm_count"), arms, arms_basis))
        if abs(_f(c.get("available_for_test_usd")) - available) > 0.01:
            faults.append("available_for_test_usd $%g, budget less allocations gives $%g"
                          % (_f(c.get("available_for_test_usd")), available))
        chosen = [o for o in options if o.get("bookable")]
        want = (max(chosen, key=lambda o: (o["needed_per_arm"], -_f(o["estimated_cost_usd"])))["slot"]
                if chosen else None)
        if c.get("chosen_slot") != want:
            faults.append("chosen_slot %r, the largest bookable slot is %r" % (c.get("chosen_slot"), want))
        if c.get("fits_deadline") is not (c.get("chosen_slot") and True or
                                          min(options, key=lambda o: _f(o["estimated_cost_usd"]))["timing_ok"]):
            faults.append("fits_deadline %r does not match the slot it reports on" % c.get("fits_deadline"))
    if abs(unallocated - available) > 0.01:
        faults.append("unallocated_budget_usd $%g is not budget less rollout ($%g) -- a test cost "
                      "appears to have been deducted" % (unallocated, available))
    return faults



def evaluate_case(
        con: sqlite3.Connection,
        request: dict[str, Any],
        row: dict[str, Any],
        header_ok: bool,
) -> tuple[dict[str, Any], list[dict[str, Any]] | None]:
    """Run the five checks for one case. Returns {check: (passed, note)}."""
    as_of = request["as_of"]
    budget = _f(request["budget_usd"])
    try:
        allocations = json.loads(row["allocations_json"])
        metrics_out = json.loads(row["decision_metrics_json"])
        comparisons = json.loads(row["comparisons_json"])
        refs = json.loads(row["evidence_refs_json"])
        recs = json.loads(row["creative_recommendations_json"])
        parsed = True
    except (ValueError, TypeError) as exc:
        return {c: (False, "unreadable JSON: %s" % exc) for c in CHECKS}, None

    candidates, ad_limits, scopes = independent.candidates(con, request, as_of)
    reservation = independent.RESERVATION in (request["question"] or "")
    if reservation:
        independent.apply_reservation(request, candidates)
    by_pair = {(c["ad_variant_id"], c["scope_id"]): c for c in candidates}
    eligible = {s["scope_id"] for s in scopes if s["eligible"]}
    scope_cap = {s["scope_id"]: s["max_spend_usd"] for s in scopes}
    ad_cap = {(l["ad_id"], l["scope_id"]): l["max_spend_usd"] for l in ad_limits
              if l["max_spend_usd"] is not None}
    result = {}

    # 1. budget balance -----------------------------------------------------
    total = sum(_f(a.get("allocation_usd")) for a in allocations)
    unallocated = _f(row["unallocated_budget_usd"])
    delta = round(total + unallocated - budget, 2)
    result["budget_balance"] = (abs(delta) < 0.01,
                                "allocated $%g + unallocated $%g vs budget $%g (delta $%g)"
                                % (round(total, 2), unallocated, budget, delta))

    # 2. constraint compliance ---------------------------------------------
    problems, per_scope = [], {}
    for a in allocations:
        pair = (a.get("ad_variant_id"), (a.get("scope") or {}).get("scope_id"))
        amount = _f(a.get("allocation_usd"))
        per_scope[pair[1]] = per_scope.get(pair[1], 0.0) + amount
        if pair[1] not in eligible:
            problems.append("%s funded in ineligible scope %s" % pair)
        c = by_pair.get(pair)
        if c is None:
            problems.append("%s has no delivery record in %s by the cutoff" % pair)
            continue
        if c["secondary"]["meets_limit"] is not True:
            problems.append("%s in %s funded while %s is %s" % (
                pair[0], pair[1], c["secondary"]["name"],
                "unsettled" if c["secondary"]["meets_limit"] is None else "outside the limit"))
        cap = ad_cap.get(pair)
        if cap is not None and amount > cap + 0.01:
            problems.append("%s in %s allocated $%g over its $%g variant cap" % (pair[0], pair[1], amount, cap))
    for scope_id, spent in per_scope.items():
        cap = scope_cap.get(scope_id)
        if cap is not None and spent > cap + 0.01:
            problems.append("%s allocated $%g over its $%g placement cap" % (scope_id, round(spent, 2), cap))
    result["constraint_compliance"] = (not problems, "; ".join(problems) or
                                       "%d allocation(s) within eligibility, placement and variant caps"
                                       % len(allocations))

    # 3. evidence backing ---------------------------------------------------
    cited = {r.get("source_id") for r in refs}
    gaps = []
    for a in allocations:
        pair = (a.get("ad_variant_id"), (a.get("scope") or {}).get("scope_id"))
        c = by_pair.get(pair)
        if c is None:
            continue
        # A full-budget reservation is funded on a projection, but the projection must rest
        # on confirmed historical outcomes, so the citation check below still applies.
        allowed = ("projected",) if reservation else ("confirmed",)
        if c["primary"]["status"] not in allowed or c["primary"]["value"] is None:
            gaps.append("%s in %s funded without a %s %s" % (
                pair[0], pair[1], allowed[0], c["primary"]["name"]))
        if reservation and c["primary"]["value"] is not None and c["primary"]["value"] <= 0:
            gaps.append("%s in %s funded on a non-positive projected net value" % pair)
        if not set(c["evidence"]) & cited:
            gaps.append("%s in %s cites none of its own reports" % pair)
    for m in metrics_out:
        c = by_pair.get((m.get("ad_variant_id"), (m.get("scope") or {}).get("scope_id")))
        if c is None:
            gaps.append("metric reported for a placement with no delivery record by the cutoff")
            continue
        if m["primary"].get("value") != c["primary"]["value"]:
            gaps.append("%s in %s reports %s %r, records give %r" % (
                m["ad_variant_id"], m["scope"]["scope_id"], c["primary"]["name"],
                m["primary"].get("value"), c["primary"]["value"]))
        if m["secondary"].get("value") != c["secondary"]["value"]:
            gaps.append("%s in %s reports %s %r, records give %r" % (
                m["ad_variant_id"], m["scope"]["scope_id"], c["secondary"]["name"],
                m["secondary"].get("value"), c["secondary"]["value"]))
    result["evidence_backing"] = (not gaps, "; ".join(gaps[:4]) or
                                  "%d metric entries recomputed from the source records" % len(metrics_out))

    # 4. comparison validity ------------------------------------------------
    real_arms = independent.ab_arms(con, [d for c in candidates for d in c["delivery_ids"]], as_of)
    issues = []
    for comp in comparisons:
        if comp.get("status") == "analyzed":
            cid = comp.get("comparison_id")
            if cid not in real_arms:
                issues.append("%s is not a comparison visible at the cutoff" % cid)
            else:
                unknown = set(comp.get("arms") or []) - real_arms[cid]
                if unknown:
                    issues.append("%s cites unknown arms %s" % (cid, sorted(unknown)))
                if not comp.get("finding"):
                    issues.append("%s reports no finding" % cid)
        elif comp.get("status") == "proposed":
            if comp.get("comparison_id") is not None:
                issues.append("a proposed test carries a comparison ID")
            if not comp.get("decision_rule"):
                issues.append("a proposed test states no decision rule")
            if not comp.get("held_fixed"):
                issues.append("a proposed test holds nothing fixed")
        else:
            issues.append("comparison with status %r" % comp.get("status"))
    result["comparison_validity"] = (not issues, "; ".join(issues[:4]) or
                                     "%d comparison entr(ies) reference recorded arms or state a decision rule"
                                     % len(comparisons))

    # 6. test feasibility ---------------------------------------------------
    # Re-derives the test economics from the request text and the plan's own allocations.
    # The invariant that matters most: a proposed test's cost must never reduce
    # unallocated_budget_usd, which the contract computes from the rollout alone.
    arms, arms_basis = independent.arm_count(
        con, request, [d for c in candidates for d in c["delivery_ids"]])
    terms = independent.test_price(request, arms)
    proposed = [c for c in comparisons if c.get("status") == "proposed"]
    carriers = [c for c in proposed if "estimated_cost_usd" in c]
    faults = []
    if terms is None:
        if carriers:
            faults = _check_slots(carriers, [l["reason"] for l in ad_limits if l.get("reason")],
                                  request, round(budget - total, 2), unallocated, arms,
                                  arms_basis)
            if not faults:
                result["test_feasibility"] = (
                    True, "slot result dates, prices and verdicts re-derived from the signed quote "
                          "in the ad spend limits; unallocated_budget_usd untouched")
        else:
            result["test_feasibility"] = (True, "no test price published, no feasibility fields expected")
    else:
        expected_cost = round(terms["per_arm_usd"] * terms["arms"] + terms["one_time_fee_usd"], 2)
        expected_available = round(budget - total, 2)
        if not carriers:
            faults.append("request publishes a $%g per-arm price but no proposed test reports its cost"
                          % terms["per_arm_usd"])
        for c in carriers:
            if abs(_f(c.get("estimated_cost_usd")) - expected_cost) > 0.01:
                faults.append("estimated_cost_usd $%g, text gives %d arms x $%g plus $%g = $%g" % (
                    _f(c.get("estimated_cost_usd")), terms["arms"], terms["per_arm_usd"],
                    terms["one_time_fee_usd"], expected_cost))
            if abs(_f(c.get("available_for_test_usd")) - expected_available) > 0.01:
                faults.append("available_for_test_usd $%g, budget less allocations gives $%g" % (
                    _f(c.get("available_for_test_usd")), expected_available))
            if c.get("fits_budget") is not (_f(c.get("available_for_test_usd")) >= _f(c.get("estimated_cost_usd"))):
                faults.append("fits_budget %r contradicts its own cost and available figures"
                              % c.get("fits_budget"))
            # null is a legitimate verdict: it means the request names no review date.
            # Re-derive which of the two it should be rather than trusting the planner.
            stated = independent.review_date(request.get("question"), request.get("as_of"))
            got = c.get("fits_deadline")
            if stated is None and got is not None:
                faults.append("fits_deadline is %r but the request states no review date to "
                              "time the test against" % got)
            elif stated is not None and not isinstance(got, bool):
                faults.append("fits_deadline is %r though the request states a review date of %s"
                              % (got, stated.isoformat()))
        # the contract invariant, checked independently of how the plan was composed
        if abs(unallocated - expected_available) > 0.01:
            faults.append("unallocated_budget_usd $%g is not budget less rollout ($%g) -- a test cost "
                          "appears to have been deducted" % (unallocated, expected_available))
    if "test_feasibility" not in result:
        result["test_feasibility"] = (not faults, "; ".join(faults[:4]) or
                                      "test cost $%g and $%g available re-derived from the request text "
                                      "and the rollout; unallocated_budget_usd untouched"
                                      % (round(terms["per_arm_usd"] * terms["arms"]
                                               + terms["one_time_fee_usd"], 2), round(budget - total, 2)))

    # 5. completeness -------------------------------------------------------
    missing = [c for c in COLUMNS if c not in row]
    for name, value in (("allocations_json", allocations), ("decision_metrics_json", metrics_out),
                        ("comparisons_json", comparisons), ("evidence_refs_json", refs),
                        ("creative_recommendations_json", recs)):
        if not isinstance(value, list):
            missing.append("%s is not an array" % name)
    if not (row.get("rationale") or "").strip():
        missing.append("rationale is empty")
    if allocations and not metrics_out:
        missing.append("funded placements with no decision metrics")
    if not allocations and unallocated != budget:
        missing.append("nothing funded but the budget is not fully unallocated")
    if not header_ok:
        missing.append("submission header does not match the published contract")
    result["completeness"] = (not missing, "; ".join(missing) or
                              "all contract columns present and populated")
    return result, candidates


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--submission", default=os.path.join(ROOT, "output.csv"))
    ap.add_argument("--requests", default=os.path.join(ROOT, "dataset", "marketing_requests.csv"))
    args = ap.parse_args()

    con = independent.connect()
    with open(args.requests, newline="", encoding="utf-8") as fh:
        requests = list(csv.DictReader(fh))
    with open(args.submission, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        header_ok = reader.fieldnames == COLUMNS
        rows = {r["case_id"]: r for r in reader}

    totals = {c: 0 for c in CHECKS}
    verdicts, validation_rows = [], []
    for request in requests:
        cid = request["case_id"]
        row = rows.get(cid)
        if row is None:
            res = {c: (False, "no row for this case in the submission") for c in CHECKS}
        else:
            res, _ = evaluate_case(con, request, row, header_ok)
        passed = [c for c in CHECKS if res[c][0]]
        for c in passed:
            totals[c] += 1
        verdicts.append({"case_id": cid, "campaign_id": request["campaign_id"],
                         "verdict": "pass" if len(passed) == len(CHECKS) else "fail",
                         "checks": {c: {"passed": res[c][0], "note": res[c][1]} for c in CHECKS}})
        for c in CHECKS:
            validation_rows.append({"case_id": cid, "check": c,
                                    "result": "pass" if res[c][0] else "fail", "detail": res[c][1]})

    n = len(requests)
    summary = {"submission": os.path.basename(args.submission), "cases_evaluated": n,
               "header_matches_contract": header_ok,
               "checks": {c: {"passed": totals[c], "failed": n - totals[c],
                              "pass_rate": round(totals[c] / n, 4)} for c in CHECKS},
               "cases_passing_all_checks": sum(1 for v in verdicts if v["verdict"] == "pass")}

    with open(os.path.join(ROOT, "eval_results.json"), "w", encoding="utf-8") as fh:
        json.dump({"summary": summary, "cases": verdicts}, fh, indent=2)
    with open(os.path.join(ROOT, "validation_report.csv"), "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["case_id", "check", "result", "detail"])
        w.writeheader()
        w.writerows(validation_rows)
    write_markdown(summary, verdicts)
    print(json.dumps(summary, indent=2))


def write_markdown(summary: dict[str, Any], verdicts: list[dict[str, Any]]) -> None:
    path = os.path.join(HERE, "evaluation.md")
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("# Evaluation\n\n")
        fh.write("Evaluator: `code/evaluation/main.py`, run against `%s` for all %d scored requests.\n\n"
                 % (summary["submission"], summary["cases_evaluated"]))
        fh.write("## Checks\n\n| Check | What it verifies | Passed | Failed |\n| --- | --- | --- | --- |\n")
        descriptions = {
            "budget_balance": "allocated + unallocated equals the request budget exactly",
            "constraint_compliance": "funded placements are eligible, within placement and variant caps, and confirmed inside the secondary limit",
            "evidence_backing": "every funded placement and reported metric is recomputed from the cited source records",
            "comparison_validity": "completed comparisons cite recorded comparison and arm IDs visible at the cutoff; proposed tests state what is held fixed and the decision rule",
            "completeness": "contract columns present, JSON arrays well formed, rationale populated",
            "test_feasibility": "where the request publishes a per-arm test price, the cost, the budget available after rollout and the budget verdict re-derive from the request text, and no test cost has been deducted from unallocated_budget_usd",
        }
        for c in CHECKS:
            s = summary["checks"][c]
            fh.write("| `%s` | %s | %d | %d |\n" % (c, descriptions[c], s["passed"], s["failed"]))
        fh.write("\n**%d of %d cases pass all six checks.**\n\n## Verdict by case\n\n"
                 % (summary["cases_passing_all_checks"], summary["cases_evaluated"]))
        fh.write("| case_id | campaign_id | verdict | notes |\n| --- | --- | --- | --- |\n")
        for v in verdicts:
            failed = [c for c in CHECKS if not v["checks"][c]["passed"]]
            note = ("; ".join("**%s**: %s" % (c, v["checks"][c]["note"]) for c in failed) if failed
                    else v["checks"]["constraint_compliance"]["note"])
            fh.write("| %s | %s | %s | %s |\n" % (v["case_id"], v["campaign_id"], v["verdict"],
                                                  note.replace("|", "\\|")))


if __name__ == "__main__":
    main()
