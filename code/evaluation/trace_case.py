"""Step-by-step allocation trace for hand-verification.

Narrates the real pipeline: it calls plan.build_candidates and plan.allocate, then
re-walks the greedy fill and HALTS if its narration disagrees with what the pipeline
actually produced, so the trace can never drift from the code it describes.

    py -3 code/evaluation/trace_case.py case_36 case_59
"""
from typing import Any
import sqlite3
import csv
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
for _candidate in (os.path.join(os.path.dirname(os.path.dirname(HERE)), "code"),
                   os.path.dirname(HERE)):
    if os.path.isfile(os.path.join(_candidate, "tools.py")):
        sys.path.insert(0, _candidate)
        break

import plan
import tools

ROOT = tools.ROOT

csv.field_size_limit(10 ** 7)


class Halt(Exception):
    pass


def _f(v: Any, d: float | None = None) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def wrap(text: str, width: int = 96, indent: str = '    ') -> str:
    out, line = [], ""
    for word in (text or "").split():
        if len(line) + len(word) + 1 > width:
            out.append(indent + line)
            line = word
        else:
            line = (line + " " + word).strip()
    if line:
        out.append(indent + line)
    return "\n".join(out)


def trace(con: sqlite3.Connection, request: dict[str, Any]) -> None:
    cid = request["case_id"]
    budget = _f(request["budget_usd"], 0.0)
    as_of = request["as_of"]
    print("=" * 104)
    print("CASE %s   campaign=%s   budget=$%g   as_of=%s   objective=%s"
          % (cid, request["campaign_id"], budget, as_of, request["objective"]))
    print("           secondary=%s %s %s%%   success_event=%s"
          % (request["secondary_metric"], request["secondary_operator"],
             request["secondary_limit_pct"], request["success_event"]))

    print("\n[1] RAW REQUEST TEXT")
    print(wrap(request["question"]))

    scopes = tools.get_case_scopes(con, cid)
    candidates, ad_limits = plan.build_candidates(con, request, scopes, as_of)
    reservation = plan._RESERVATION in (request["question"] or "")

    print("\n[2] CONTRIBUTION PARSE   mode=%s" % ("RESERVATION" if reservation else "INLINE/NORMAL"))
    print("    outcome_value_usd column = %r   incentive_cost_usd column = %r"
          % (request["outcome_value_usd"], request["incentive_cost_usd"]))
    terms = plan.contribution_terms(request, ad_limits)
    if not terms:
        print("    no published contribution terms found")
    for ad_id, value in sorted(terms.items()):
        src, pattern = None, None
        for limit in ad_limits:
            if limit["ad_id"] == ad_id and plan._LIMIT_VALUE.search(limit["reason"] or ""):
                src = "ad_limits.reason (%s)" % limit["limit_id"]
                pattern = plan._LIMIT_VALUE.pattern
                print("    %s -> $%g" % (ad_id, value))
                print("      regex : %s" % pattern)
                print("      source: %s" % src)
                print(wrap('text  : "%s"' % limit["reason"], indent="        "))
                break
        if src is None:
            pattern = plan._INLINE_VALUE.pattern
            quoted = [m.group(0) for m in plan._INLINE_VALUE.finditer(request["question"] or "")
                      if m.group(2) == ad_id]
            print("    %s -> $%g" % (ad_id, value))
            print("      regex : %s" % pattern)
            print("      source: question text")
            print(wrap('match : "%s"' % (quoted[0] if quoted else "?"), indent="        "))
        # HALT: the parsed number must appear verbatim in the source it came from
        haystack = (request["question"] or "") + " ".join(l["reason"] or "" for l in ad_limits)
        as_written = ("%g" % value)
        if as_written not in haystack and ("%.2f" % value) not in haystack:
            raise Halt("parsed contribution $%s for %s does not appear in the source text"
                       % (as_written, ad_id))

    allocations, unallocated, fundable, skipped = plan.allocate(request, candidates)

    print("\n[3] CANDIDATES (eligible placements with deliveries by the cutoff)")
    if reservation:
        print("    note: primary below is the PROJECTED net value the ranking used; spend and")
        print("          outcomes are the historical basis for that projection (see [3b])")
    print("    %-8s %-11s %-9s %-7s %-26s %-28s %s"
          % ("ad", "scope", "spend", "outcomes", "primary", "secondary", "efficiency"))
    eff = {}
    for c in sorted(candidates, key=lambda c: (c["ad_variant_id"], c["scope_id"])):
        p, s = c["primary"], c["secondary"]
        key = plan._rank_key(request["objective"], c) if p["value"] is not None else None
        eff[(c["ad_variant_id"], c["scope_id"])] = key
        print("    %-8s %-11s $%-8g %-8s %-26s %-28s %s"
              % (c["ad_variant_id"], c["scope_id"], c["spend_usd"], c["outcomes"],
                 "%s=%s (%s)" % (p["name"], p["value"], p["status"]),
                 "%s%% %s (%s)" % (s["value"], "PASS" if s["meets_limit"] else
                                   ("FAIL" if s["meets_limit"] is False else "UNSETTLED"), s["status"]),
                 "n/a" if key is None else ("%.4f" % -key if request["objective"] != "cost_per_outcome"
                                            else "%.4f" % key)))
        # HALT: a passing constraint whose number is outside the limit
        if s["meets_limit"] is True and s["value"] is not None:
            lim, op = _f(request["secondary_limit_pct"]), request["secondary_operator"]
            if (op == "<=" and s["value"] > lim) or (op == ">=" and s["value"] < lim):
                raise Halt("%s in %s marked PASS at %g%% against %s %g%%"
                           % (c["ad_variant_id"], c["scope_id"], s["value"], op, lim))

    if reservation:
        print("\n[3b] RESERVATION PROJECTION (request states the arithmetic)")
        for c in sorted(candidates, key=lambda c: c["ad_variant_id"]):
            if "projected_outcomes" in c:
                inc = _f(request["incentive_cost_usd"], 0.0)
                print("    %-8s price=$%-7g historical %g outcomes / $%g spend = %.6f per $"
                      % (c["ad_variant_id"], c["reservation_price_usd"], c["outcomes"],
                         c["spend_usd"], c["outcomes"] / c["spend_usd"]))
                print("             floor(%g x %.6f) = %d whole outcomes"
                      % (c["reservation_price_usd"], c["outcomes"] / c["spend_usd"],
                         c["projected_outcomes"]))
                print("             %d x ($%g contribution - $%g incentive) - $%g price = $%g net"
                      % (c["projected_outcomes"], c["contribution_usd"], inc,
                         c["reservation_price_usd"], c["primary"]["value"]))

    print("\n[4] GREEDY WALK   (order: best efficiency first)")
    remaining = budget
    scope_room = {c["scope_id"]: c["scope_cap_usd"] for c in fundable}
    narrated = []
    # rejected before ranking: ineligible evidence, breached limit, no capacity
    fundable_pairs = {(c["ad_variant_id"], c["scope_id"]) for c in fundable}
    for c in sorted(skipped, key=lambda c: (c["ad_variant_id"], c["scope_id"])):
        if (c["ad_variant_id"], c["scope_id"]) in fundable_pairs:
            continue  # these appear in the walk below, where the budget runs out
        print("    REJECT %-8s %-11s %s" % (c["ad_variant_id"], c["scope_id"], c.get("skip_reason")))
    for c in fundable:
        pair = (c["ad_variant_id"], c["scope_id"])
        caps = ["budget remaining $%g" % remaining]
        amount = remaining
        if c["ad_cap_usd"] is not None:
            caps.append("variant cap $%g" % c["ad_cap_usd"])
            amount = min(amount, c["ad_cap_usd"])
        room = scope_room.get(c["scope_id"])
        if room is not None:
            caps.append("placement room $%g" % room)
            amount = min(amount, room)
        amount = round(amount, 2)
        verdict = "FUND" if amount > 0 else "SKIP"
        print("    %s  %-8s %-11s efficiency=%s, %s=%s, secondary=%g%% vs %s %s%% -> %s $%g"
              % (verdict, pair[0], pair[1],
                 "n/a" if eff[pair] is None else "%.4f" % (eff[pair] if request["objective"] == "cost_per_outcome" else -eff[pair]),
                 c["primary"]["name"], c["primary"]["value"], c["secondary"]["value"],
                 request["secondary_operator"], request["secondary_limit_pct"], verdict, amount))
        print("           caps: %s" % "; ".join(caps))
        if amount > 0:
            if room is not None:
                scope_room[c["scope_id"]] = round(room - amount, 2)
            remaining = round(remaining - amount, 2)
            narrated.append((pair[0], pair[1], amount))
        print("           remaining budget after this step: $%g" % remaining)
        if remaining < -0.001:
            raise Halt("remaining budget went negative ($%g) after %s in %s" % (remaining, pair[0], pair[1]))

    real = sorted((a["ad_variant_id"], a["scope"]["scope_id"], _f(a["allocation_usd"]))
                  for a in allocations)
    if sorted(narrated) != real:
        raise Halt("narration %s disagrees with the pipeline's own allocation %s" % (sorted(narrated), real))

    total = sum(a[2] for a in real)
    print("\n[5] FINAL")
    print("    {allocated: $%g, unallocated: $%g, reason: \"%s\"}"
          % (total, unallocated, _reason(request, allocations, skipped, unallocated)))
    if abs(total + unallocated - budget) > 0.01:
        raise Halt("allocated $%g + unallocated $%g != budget $%g" % (total, unallocated, budget))
    print("    identity check: $%g + $%g = $%g == budget $%g  OK" % (total, unallocated, total + unallocated, budget))


def _reason(
        request: dict[str, Any],
        allocations: list[dict[str, Any]],
        skipped: list[dict[str, Any]],
        unallocated: float,
) -> str:
    if not allocations:
        return next((c["skip_reason"] for c in skipped if c.get("skip_reason")),
                    "no eligible placement with delivery records by the cutoff")
    if not unallocated:
        return "budget fully committed to the best supported placements"
    return next((c["skip_reason"] for c in skipped if c.get("skip_reason")),
                "spend caps in the approved placements")


def main() -> int:
    wanted = sys.argv[1:]
    with open(os.path.join(ROOT, "dataset", "marketing_requests.csv"), newline="", encoding="utf-8") as fh:
        requests = {r["case_id"]: r for r in csv.DictReader(fh)}
    con = tools.connect()
    tools.build_brief_index(con)
    for cid in wanted:
        if cid not in requests:
            print("no such case: %s" % cid)
            return 2
        try:
            trace(con, requests[cid])
        except Halt as exc:
            print("\n*** HALT on %s: %s" % (cid, exc))
            return 1
    print("=" * 104)
    print("traced %d case(s), no halt conditions triggered" % len(wanted))
    return 0


if __name__ == "__main__":
    sys.exit(main())
