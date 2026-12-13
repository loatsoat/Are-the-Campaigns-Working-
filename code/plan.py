"""Turn retrieved evidence into one campaign plan per scored request."""
import sqlite3
from typing import Any
import re

import metrics
import tools

# Questions occasionally set an evidence floor, e.g. "Require at least 9 confirmed
# outcomes before funding an unproven option."
_MIN_OUTCOMES = re.compile(r"at least (\d+) confirmed outcomes", re.I)

# Some net_value requests publish the signed contribution per qualifying unit per ad,
# either inline in the question or in the reason on the ad's spend limit.
_INLINE_VALUE = re.compile(r"\$([0-9]+(?:\.[0-9]+)?)[^$]*?\bfor (ad_\d+)", re.I)
_LIMIT_VALUE = re.compile(r"[Cc]ontribution is \$([0-9]+(?:\.[0-9]+)?) per qualifying", re.I)
# "The reservations are full-budget alternatives. Use at most one ..."
_RESERVATION = "full-budget alternatives"


def contribution_terms(request: dict[str, Any], ad_limits: list[dict[str, Any]]) -> dict[str, Any]:
    """Signed contribution per qualifying outcome, by ad, where the request publishes one."""
    terms = {}
    for limit in ad_limits:
        hit = _LIMIT_VALUE.search(limit["reason"] or "")
        if hit:
            terms[limit["ad_id"]] = float(hit.group(1))
    for amount, ad_id in _INLINE_VALUE.findall(request["question"] or ""):
        terms.setdefault(ad_id, float(amount))
    return terms


def _f(value: Any, default: float | None = None) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _ad_cap(ad_limits: list[dict[str, Any]], ad_id: str, scope_id: str) -> float | None:
    """Per-ad-and-placement spend ceiling from ad_limits, if one is in force."""
    caps = [l["max_spend_usd"] for l in ad_limits
            if l["scope_id"] == scope_id and l["ad_id"] == ad_id and l["max_spend_usd"] is not None]
    return min(caps) if caps else None


def build_candidates(
        con: sqlite3.Connection,
        request: dict[str, Any],
        scopes: list[dict[str, Any]],
        as_of: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """One candidate per (ad, eligible placement) that actually delivered by the cutoff."""
    scope_by_id = {s["scope_id"]: s for s in scopes}
    eligible = [s["scope_id"] for s in scopes if s["eligible"]]
    deliveries = tools.get_deliveries(con, eligible, as_of)
    client_ads = {a["ad_id"]: a for a in tools.get_ads(con, request["campaign_id"])
                  if a["ad_source"] == "campaign"}
    by_pair = {}
    for d in deliveries:
        if d["ad_id"] not in client_ads:
            continue  # peer deliveries are benchmarks, not fundable placements
        by_pair.setdefault((d["ad_id"], d["scope_id"]), []).append(d)

    ad_limits = tools.get_ad_limits(con, eligible, as_of)
    objective = request["objective"]
    limit_pct = _f(request["secondary_limit_pct"])
    terms = contribution_terms(request, ad_limits)
    out = []
    for (ad_id, scope_id), rows in sorted(by_pair.items()):
        ids = [d["delivery_id"] for d in rows]
        spend = sum(d["spend_usd"] or 0.0 for d in rows)
        count, status, outcome_refs = metrics.outcome_evidence(
            tools.get_outcome_reports(con, ids), request["success_event"], as_of)
        name, value, unit = metrics.primary_metric(
            objective, spend, count, terms.get(ad_id, request["outcome_value_usd"]),
            request["incentive_cost_usd"])
        if value is None and status == "confirmed":
            status = "unavailable"
        secondary, sec_refs = metrics.secondary_evidence(
            tools.get_secondary_reports(con, ids), request["secondary_metric"],
            request["secondary_operator"], limit_pct, as_of)
        out.append({
            "ad_variant_id": ad_id, "scope_id": scope_id, "delivery_ids": ids,
            "spend_usd": round(spend, 2), "outcomes": count,
            "primary": {"name": name, "value": value, "unit": unit, "status": status},
            "secondary": secondary,
            "ad_cap_usd": _ad_cap(ad_limits, ad_id, scope_id),
            "contribution_usd": terms.get(ad_id),
            "scope_cap_usd": scope_by_id[scope_id].get("max_spend_usd"),
            "evidence": outcome_refs + sec_refs,
            "ad": client_ads[ad_id], "scope": scope_by_id[scope_id],
        })
    return out, ad_limits


def apply_reservation_terms(
        request: dict[str, Any],
        candidates: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Reservation requests book one full-budget placement instead of splitting the budget.

    The request states the arithmetic: project whole qualifying outcomes by multiplying the
    reservation price by historical outcomes per historical ad dollar and rounding down, take
    the signed contribution per order less the per-order incentive, then subtract the price.
    """
    incentive = _f(request["incentive_cost_usd"], 0.0)
    budget = _f(request["budget_usd"], 0.0)
    for c in candidates:
        price = c["ad_cap_usd"] if c["ad_cap_usd"] is not None else budget
        contribution = c["contribution_usd"]
        if contribution is None or not c["spend_usd"] or c["primary"]["status"] != "confirmed":
            c["primary"] = dict(c["primary"], value=None, status="unavailable")
            continue
        projected = int(price * c["outcomes"] / c["spend_usd"])  # whole outcomes, rounded down
        c["reservation_price_usd"] = price
        c["projected_outcomes"] = projected
        c["primary"] = {"name": "net_value", "unit": "USD", "status": "projected",
                        "value": round(projected * (contribution - incentive) - price, 2)}
    return candidates


def _rank_key(objective: str, c: dict[str, Any]) -> float:
    """Lower sorts first. net_value is ranked per dollar of observed spend, which is how
    the client compares placements that ran on different budgets."""
    value = c["primary"]["value"]
    if objective == "cost_per_outcome":
        return value
    if objective == "net_value" and c["spend_usd"]:
        return -(value / c["spend_usd"])
    return -value


def allocate(
        request: dict[str, Any],
        candidates: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], float, list[dict[str, Any]], list[dict[str, Any]]]:
    """Greedy allocation: best supported option first, never past a limit or the budget.

    A candidate is fundable only with a confirmed primary value and a secondary metric
    that is confirmed to meet the client's limit. Everything else stays unallocated.
    """
    budget = _f(request["budget_usd"], 0.0)
    objective = request["objective"]
    floor = _MIN_OUTCOMES.search(request["question"] or "")
    min_outcomes = int(floor.group(1)) if floor else 0

    reservation = _RESERVATION in (request["question"] or "")
    if reservation:
        apply_reservation_terms(request, candidates)
    ok_status = ("projected",) if reservation else ("confirmed",)

    fundable, skipped = [], []
    for c in candidates:
        reason = None
        if c["primary"]["status"] not in ok_status or c["primary"]["value"] is None:
            reason = "no %s %s at the cutoff (%s)" % (ok_status[0], c["primary"]["name"], c["primary"]["status"])
        elif reservation and c["primary"]["value"] <= 0:
            reason = "projected net value of $%g does not pay back the $%g reservation" % (
                c["primary"]["value"], c.get("reservation_price_usd") or 0)
        elif c["secondary"]["meets_limit"] is None:
            reason = "%s is %s at the cutoff, so the limit check cannot be settled" % (
                c["secondary"]["name"], c["secondary"]["status"])
        elif not c["secondary"]["meets_limit"]:
            reason = "%s is %.2f%%, outside the %s %.1f%% limit" % (
                c["secondary"]["name"], c["secondary"]["value"],
                c["secondary"]["operator"], c["secondary"]["limit"])
        elif (c["outcomes"] or 0) < min_outcomes:
            reason = "only %s confirmed outcomes, below the %d required before funding" % (
                0 if c["outcomes"] is None else c["outcomes"], min_outcomes)
        elif c["ad_cap_usd"] is not None and c["ad_cap_usd"] <= 0:
            reason = "no remaining spend capacity for this variant in this placement"
        (skipped if reason else fundable).append(
            dict(c, skip_reason=reason) if reason else c)

    fundable.sort(key=lambda c: (_rank_key(objective, c), c["ad_variant_id"], c["scope_id"]))
    if reservation:
        for c in fundable[1:]:
            c["skip_reason"] = "only one full-budget reservation can be taken and a better one was available"
            skipped.append(c)
        fundable = fundable[:1]

    # A scope's max_spend_usd is the placement's own budget, shared by every variant
    # running there, so it is drawn down as allocations are made.
    scope_room = {c["scope_id"]: c["scope_cap_usd"] for c in fundable}
    allocations, remaining = [], budget
    for c in fundable:
        if remaining <= 0:
            c["skip_reason"] = "budget exhausted by better supported placements"
            skipped.append(c)
            continue
        caps = [remaining]
        if c["ad_cap_usd"] is not None:
            caps.append(c["ad_cap_usd"])
        room = scope_room.get(c["scope_id"])
        if room is not None:
            caps.append(room)
        amount = round(min(caps), 2)
        if amount <= 0:
            c["skip_reason"] = ("placement spend cap already committed to better supported variants"
                                if room is not None and room <= 0 else
                                "no remaining spend capacity for this variant in this placement")
            skipped.append(c)
            continue
        if room is not None:
            scope_room[c["scope_id"]] = round(room - amount, 2)
        allocations.append({"ad_variant_id": c["ad_variant_id"],
                            "scope": {"scope_id": c["scope_id"]},
                            "allocation_usd": int(amount) if amount == int(amount) else amount})
        remaining = round(remaining - amount, 2)
    unallocated = round(budget - sum(_f(a["allocation_usd"], 0.0) for a in allocations), 2)
    return allocations, (int(unallocated) if unallocated == int(unallocated) else unallocated), fundable, skipped
