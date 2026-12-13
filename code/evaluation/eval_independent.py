"""Independent recomputation of output.csv from the raw SQLite tables.

Deliberately imports nothing from the planner: its own connection, its own join
path, its own regexes, its own arithmetic. Where this file disagrees with
output.csv the disagreement is the deliverable -- it is reported, never fixed.

Arithmetic derived from the request columns and the published worked plans, not
from the planner source:
  cost_per_outcome      spend / outcomes
  net_value             outcomes * (contribution - incentive) - spend
  max_confirmed_outcomes  outcomes
  secondary             100 * numerator / denominator
Evidence is point-in-time: reported_on <= as_of and (settles_on is null or
settles_on <= as_of); per delivery the latest visible report supersedes earlier
ones (restatement, never accumulation).
"""
from collections.abc import Sequence
from typing import Any

import csv
import json
import os
import re
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def _find_dataset() -> str:
    """Deliberately duplicated from tools.py: this file imports nothing from the planner."""
    for base in (os.path.dirname(os.path.dirname(HERE)), os.path.dirname(HERE), os.getcwd()):
        found = os.path.join(base, "dataset")
        if os.path.isdir(found):
            return found
    return os.path.join(os.path.dirname(os.path.dirname(HERE)), "dataset")


DATA = _find_dataset()
ROOT = os.path.dirname(DATA)
TOL = 0.01

# Contribution per qualifying unit, parsed here independently of the planner.
RE_INLINE = re.compile(r"\$\s*([\d.]+)\s*(?:per qualifying unit\s*)?for (ad_\d+)", re.I)
RE_RESERVE = re.compile(r"[Cc]ontribution is \$\s*([\d.]+) per qualifying")


def db() -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    for name in (
        "case_scopes", "delivery_report", "outcome_reports",
        "secondary_reports", "ad_limits",
    ):
        con.execute("ATTACH ? AS %s" % name, (os.path.join(DATA, name + ".sqlite"),))
    con.row_factory = sqlite3.Row
    return con


def visible(reported_on: str | None, settles_on: str | None, as_of: str) -> bool:
    if not reported_on or reported_on > as_of:
        return False
    return not settles_on or settles_on <= as_of


def deliveries(con: sqlite3.Connection, scope_id: str, ad_id: str, as_of: str) -> list[str]:
    """Raw join path: scope + ad, spend above zero, delivered by the cutoff."""
    return [
        r["delivery_id"]
        for r in con.execute(
            "SELECT delivery_id FROM delivery_report.delivery_report "
            "WHERE scope_id = ? AND ad_id = ? AND spend_usd > 0 AND delivery_date <= ?",
            (scope_id, ad_id, as_of),
        )
    ]


def spend(con: sqlite3.Connection, ids: Sequence[str]) -> float:
    if not ids:
        return 0.0
    q = "SELECT SUM(spend_usd) s FROM delivery_report.delivery_report WHERE delivery_id IN (%s)"
    return con.execute(q % ",".join("?" * len(ids)), ids).fetchone()["s"] or 0.0


def latest(rows: list[dict[str, Any]], as_of: str) -> dict[str, Any]:
    """One winner per delivery: the newest report visible at as_of."""
    best = {}
    for r in rows:
        if not visible(r["reported_on"], r["settles_on"], as_of):
            continue
        cur = best.get(r["delivery_id"])
        if cur is None or r["reported_on"] > cur["reported_on"]:
            best[r["delivery_id"]] = r
    return best


def in_flight(rows: list[dict[str, Any]], as_of: str) -> bool:
    """True when some report was filed by the cutoff but had not settled.

    The contract calls that result "still expected" -- pending -- and reserves
    unavailable for a report that is missing or a denominator that is zero
    (dataset/output_json.md). Treating an unsettled report as missing, which is what
    skipping it silently amounts to, answers the wrong question.
    """
    return any(not visible(r["reported_on"], r["settles_on"], as_of)
               and r["reported_on"] and r["reported_on"] <= as_of for r in rows)


def outcomes(con: sqlite3.Connection, ids: Sequence[str], event: str, as_of: str) -> tuple[float | None, str]:
    """(count, status). None count means the latest visible report has no number yet."""
    if not ids:
        return None, "unavailable"
    q = ("SELECT delivery_id, count, reported_on, settles_on FROM outcome_reports.outcome_reports "
         "WHERE delivery_id IN (%s) AND event = ? AND stage = 'outcome'")
    rows = con.execute(q % ",".join("?" * len(ids)), ids + [event]).fetchall()
    best = latest(rows, as_of)
    if len(best) < len(ids) or any(r["count"] is None for r in best.values()):
        return None, ("pending" if (in_flight(rows, as_of) or best) else "unavailable")
    return sum(r["count"] for r in best.values()), "confirmed"


def secondary(
        con: sqlite3.Connection,
        ids: Sequence[str],
        metric: str,
        as_of: str,
) -> tuple[float | None, str]:
    if not ids or not metric:
        return None, "unavailable"
    q = ("SELECT delivery_id, numerator, denominator, reported_on, settles_on "
         "FROM secondary_reports.secondary_reports WHERE delivery_id IN (%s) AND metric = ?")
    rows = con.execute(q % ",".join("?" * len(ids)), ids + [metric]).fetchall()
    best = latest(rows, as_of)
    if len(best) < len(ids) or any(r["numerator"] is None for r in best.values()):
        return None, ("pending" if (in_flight(rows, as_of) or best) else "unavailable")
    num = sum(r["numerator"] for r in best.values())
    den = sum(r["denominator"] for r in best.values())
    if not den:
        return None, "unavailable"  # the contract names a zero denominator explicitly
    return round(100.0 * num / den, 2), "confirmed"


def contribution(
        con: sqlite3.Connection,
        req: dict[str, Any],
        ad_id: str,
        scope_ids: Sequence[str],
) -> float | None:
    """Signed contribution per qualifying unit, from whichever source states it."""
    if req["outcome_value_usd"]:
        return float(req["outcome_value_usd"])
    for amount, who in RE_INLINE.findall(req["question"]):
        if who == ad_id:
            return float(amount)
    if scope_ids:
        q = "SELECT reason FROM ad_limits.ad_limits WHERE ad_id = ? AND scope_id IN (%s)"
        for r in con.execute(q % ",".join("?" * len(scope_ids)), [ad_id] + scope_ids):
            m = RE_RESERVE.search(r["reason"])
            if m:
                return float(m.group(1))
    return None


def meets(value: float | None, operator: str, limit: float) -> bool | None:
    if value is None or limit is None:
        return None
    return value <= limit if operator == "<=" else value >= limit


def main() -> int:
    con = db()
    reqs = {r["case_id"]: r for r in csv.DictReader(
        open(os.path.join(DATA, "marketing_requests.csv"), encoding="utf-8"))}

    matched = mismatched = 0
    skipped = []
    bad = []

    for row in csv.DictReader(open(os.path.join(ROOT, "output.csv"), encoding="utf-8")):
        case = row["case_id"]
        req = reqs[case]
        as_of = req["as_of"]
        objective = req["objective"]
        incentive = float(req["incentive_cost_usd"] or 0)
        limit = float(req["secondary_limit_pct"]) if req["secondary_limit_pct"] else None
        scope_ids = [r["scope_id"] for r in con.execute(
            "SELECT scope_id FROM case_scopes.case_scopes WHERE case_id = ?", (case,))]
        funded = {a["ad_variant_id"] for a in json.loads(row["allocations_json"] or "[]")}

        for entry in json.loads(row["decision_metrics_json"] or "[]"):
            ad_id = entry["ad_variant_id"]
            scope_id = entry["scope"]["scope_id"]
            prim = entry.get("primary") or {}
            sec = entry.get("secondary") or {}

            # A reservation projection is a forward-looking inference, not a
            # reading of the tables; recomputing it here would re-derive the
            # planner's assumption rather than check it.
            if prim.get("status") == "projected":
                skipped.append({"case_id": case, "ad_variant_id": ad_id,
                                "reason": "primary is a projection, not observed evidence"})
                continue

            ids = deliveries(con, scope_id, ad_id, as_of)
            sp = spend(con, ids)
            n, ostat = outcomes(con, ids, req["success_event"], as_of)

            if objective == "cost_per_outcome":
                value = round(sp / n, 2) if n else None
            elif objective == "max_confirmed_outcomes":
                value = n
            elif objective == "net_value":
                c = contribution(con, req, ad_id, scope_ids)
                value = round(n * (c - incentive) - sp, 2) if (n and c is not None) else None
            else:
                skipped.append({"case_id": case, "ad_variant_id": ad_id,
                                "reason": "unknown objective %r" % objective})
                continue

            sv, sstat = secondary(con, ids, req["secondary_metric"], as_of)
            checks = [
                ("primary.value", prim.get("value"), value),
                ("secondary.value", sec.get("value"), sv),
                ("secondary.meets_limit", sec.get("meets_limit"),
                 meets(sv, req["secondary_operator"], limit)),
            ]
            # Status was context here and nothing more, so a plan could mislabel every
            # unknown and still match. Only the one distinction the contract draws in
            # words is checked: a report filed but not settled, or filed without a
            # number, is pending; unavailable is for a report that is not there. Where
            # either side reports a value, or a vocabulary this script does not model
            # (partial_window, projected), there is nothing to compare.
            for field, shown, mine in (("primary.status", prim.get("status"), ostat),
                                       ("secondary.status", sec.get("status"), sstat)):
                if shown in ("pending", "unavailable") and mine in ("pending", "unavailable"):
                    checks.append((field, shown, mine))
            for field, agent, mine in checks:
                if isinstance(agent, (int, float)) and isinstance(mine, (int, float)):
                    ok = abs(agent - mine) < TOL
                else:
                    ok = agent == mine
                if ok:
                    matched += 1
                else:
                    mismatched += 1
                    bad.append({"case_id": case, "ad_variant_id": ad_id,
                                "funded": ad_id in funded, "field": field,
                                "agent_value": agent, "recomputed_value": mine,
                                "observed_spend_usd": round(sp, 2),
                                "observed_outcomes": n, "outcome_status": ostat,
                                "secondary_status": sstat,
                                "delivery_ids": ids})

    report = {"matched": matched, "mismatched": mismatched,
              "not_recomputable": len(skipped),
              "mismatched_cases": bad, "not_recomputable_cases": skipped}
    with open(os.path.join(ROOT, "mismatch_report.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
    print(json.dumps({k: report[k] for k in
                      ("matched", "mismatched", "not_recomputable")}, indent=2))
    for b in bad[:10]:
        print(b["case_id"], b["ad_variant_id"], b["field"],
              "agent=", b["agent_value"], "recomputed=", b["recomputed_value"])
    return 0


def selfcheck() -> None:
    """The restatement rule is the only non-obvious logic here; prove it fires."""
    def row(d: str, rep: str, settles: str | None, n: float) -> dict[str, Any]:
        return {"delivery_id": d, "reported_on": rep, "settles_on": settles, "count": n}

    rows = [row("d1", "2026-06-14", "2026-06-21", None),
            row("d1", "2026-06-22", None, 21)]
    assert latest(rows, "2026-06-17") == {}, "both reports are invisible at the cutoff"
    assert latest(rows, "2026-06-30")["d1"]["count"] == 21, "latest visible wins"
    assert latest([row("d1", "2026-06-01", None, 5),
                   row("d1", "2026-06-05", None, 7)], "2026-06-30")["d1"]["count"] == 7, \
        "a correction supersedes, it never accumulates"
    assert meets(3.6, "<=", 6.0) is True and meets(7.0, "<=", 6.0) is False
    assert meets(None, "<=", 6.0) is None, "unproven is not breached"
    assert in_flight(rows, "2026-06-17") is True, "filed but unsettled is in flight"
    assert in_flight(rows, "2026-06-30") is False, "settled reports are not in flight"
    assert in_flight([row("d1", "2026-07-01", None, 3)], "2026-06-30") is False, \
        "a report filed after the cutoff is not evidence in flight, it is not filed yet"
    print("selfcheck ok")


if __name__ == "__main__":
    if "--selfcheck" in sys.argv:
        selfcheck()
        sys.exit(0)
    sys.exit(main())
