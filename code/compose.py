"""Compose the narrative output columns from the retrieved evidence."""
import sqlite3
from collections.abc import Sequence
from typing import Any
import re

import creative_vision
import intent
import tools


def _ms(value: Any) -> str:
    return "%02d:%02d" % (int(value) // 60000, (int(value) % 60000) // 1000)


def _first_sentence(text: str | None, limit: int = 240) -> str | None:
    if not text:
        return None
    parts = re.split(r"(?<=[.!?])\s", text.strip())
    out = parts[0] if parts else text.strip()
    return out[:limit]


def comparisons(
        con: sqlite3.Connection,
        candidates: list[dict[str, Any]],
        allocations: list[dict[str, Any]],
        request: dict[str, Any],
        as_of: str,
        delivery_ids: Sequence[str],
        feasibility: dict[str, Any] | None = None,
        arms: int = 2,
        arms_basis: str | None = None,
) -> list[dict[str, Any]]:
    """Completed comparisons visible at the cutoff, plus one proposed follow-up test.

    `arms` is the arm count the records support, derived by the caller. The proposed
    design names as many arms as the evidence can justify and says so when that is fewer
    than the count the test is priced for, rather than inventing a creative edit nobody
    asked for to fill a third arm.
    """
    rows = tools.get_ab_tests(con, delivery_ids, as_of)
    by_test = {}
    for r in rows:
        by_test.setdefault(r["comparison_id"], []).append(r)
    by_pair = {(c["ad_variant_id"], c["scope_id"]): c for c in candidates}
    by_delivery = {d: c for c in candidates for d in c["delivery_ids"]}

    out = []
    # not `arms`: that name is the arm count this function was given
    for comparison_id, arm_rows in sorted(by_test.items()):
        findings, arm_ids = [], []
        for arm in arm_rows:
            if arm["arm_id"] not in arm_ids:
                arm_ids.append(arm["arm_id"])
            c = by_delivery.get(arm["delivery_id"])
            if not c:
                continue
            prim, sec = c["primary"], c["secondary"]
            pv = "unavailable" if prim["value"] is None else (
                "$%g" % prim["value"] if prim["unit"] == "USD" else "%g" % prim["value"])
            sv = "pending" if sec["value"] is None else "%g%%" % sec["value"]
            findings.append("%s (%s, %s): %s %s, %s %s" % (
                arm["arm_id"], c["ad_variant_id"], c["scope_id"],
                prim["name"], pv, sec["name"], sv))
        varied = _first_sentence(arm_rows[0].get("changed_element"))
        fixed = arm_rows[0].get("held_fixed") or ""
        out.append({
            "status": "analyzed",
            "comparison_id": comparison_id,
            "arms": arm_ids,
            "varied": [varied] if varied else [],
            "held_fixed": [p.strip() for p in re.split(r",| and ", fixed.split(".")[0]) if p.strip()][:8],
            "finding": "; ".join(findings) or "Arms recorded for this comparison fall outside the eligible scopes for this case.",
        })

    funded = [a for a in allocations]
    if funded:
        lead = by_pair.get((funded[0]["ad_variant_id"], funded[0]["scope"]["scope_id"]))
        scope = lead["scope"] if lead else {}
        held = [v for v in [scope.get("audience"), scope.get("channel"), "offer", "CTA"] if v]
        op = request["secondary_operator"]
        asked = intent.directive(request.get("question"))
        proposed = {
            "status": "proposed",
            "comparison_id": None,
            "arms": ["current creative", "edited creative"],
            "varied": ["creative opening"],
            "held_fixed": held,
            "decision_rule": "Switch if the edit improves %s against the funded placement and %s stays %s %s%% once both arms settle." % (
                request["objective"], request["secondary_metric"], op, request["secondary_limit_pct"]),
        }
        if asked:
            _apply_directive(proposed, asked, request, op)
        _fit_arms(proposed, arms, arms_basis, request)
        out.append(proposed)
        if feasibility:  # the request published test prices
            out[-1].update(feasibility)
    return out


def _fit_arms(
        proposed: dict[str, Any],
        arms: int,
        arms_basis: str | None,
        request: dict[str, Any],
) -> dict[str, Any]:
    """Reconcile the design's arms with the arm count the records support.

    The design is a control against each change the request names, so its arm count is
    whatever the evidence names and not a number chosen in advance. Where the records
    support more arms than the request gives changes for, the extra arms cannot be
    described: a third creative edit would be invented, not derived. The design then
    reports the arms it can specify and the shortfall, which is a question for the
    client rather than something to guess at.
    """
    named = list(proposed.get("arms") or [])
    proposed["arm_count"] = len(named)
    if arms_basis:
        proposed["arm_count_basis"] = ("%d arm(s): one control and %d named change(s); %s"
                                       % (len(named), max(len(named) - 1, 0), arms_basis))
    if arms > len(named):
        proposed["design_gap"] = (
            "the test is priced for %d arms but the request names %d change(s), so only "
            "%d arms can be specified; the remaining %d would need a stated variation "
            "before they could be booked"
            % (arms, max(len(named) - 1, 0), len(named), arms - len(named)))
    elif arms < len(named):
        proposed["design_gap"] = (
            "the request names %d change(s), which needs %d arms, but the records support "
            "only %d; the extra arm(s) would have to be priced before booking"
            % (max(len(named) - 1, 0), len(named), arms))
    if len(named) > 2:
        # "both arms" is only right for two of them
        for field in ("decision_rule", "hypothesis"):
            if proposed.get(field):
                proposed[field] = proposed[field].replace("both arms", "every arm")
    return proposed


def _apply_directive(
        proposed: dict[str, Any],
        asked: dict[str, Any],
        request: dict[str, Any],
        op: str,
) -> None:
    """Make the proposed test answer the question the request actually asked.

    Only the parts the request names are overridden. What a request names is the change
    to make and sometimes a precondition, so the arms become the funded creative against
    one arm per named change. _fit_arms then reconciles that with the arm count the
    records support.
    """
    if asked.get("hypothesis"):
        claim = asked["hypothesis"]
        if not claim.lower().startswith("whether"):
            claim = "whether a creative that %s improves %s" % (asked["quoted"], request["objective"])
        proposed["hypothesis"] = "Test %s, against the funded creative as it stands." % claim
        proposed["varied"] = [asked["quoted"]]
        proposed["arms"] = ["funded creative as it stands",
                            "same creative edited so it %s" % asked["quoted"]]
        proposed["decision_rule"] = (
            "Adopt the edit only if it improves %s against the funded placement by a margin that "
            "survives both arms settling, and %s stays %s %s%%. If the edit does not move %s, keep "
            "the current creative."
            % (request["objective"], request["secondary_metric"], op,
               request["secondary_limit_pct"], request["objective"]))
    if asked.get("named_ad"):
        proposed["arms"] = ["%s as it stands" % asked["named_ad"],
                            "%s edited" % asked["named_ad"]]
        proposed["subject_ad_id"] = asked["named_ad"]
    if asked.get("condition"):
        proposed["precondition"] = (
            "The request asks for this test only if %s; check that before booking it."
            % asked["condition"])
    proposed["asked_for"] = "parsed from the request text"


def creative_recommendations(
        con: sqlite3.Connection,
        candidates: list[dict[str, Any]],
        allocations: list[dict[str, Any]],
        as_of: str,
        peer: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Keep/edit advice for the top funded placements, cited to a segment or line of copy."""
    by_pair = {(c["ad_variant_id"], c["scope_id"]): c for c in candidates}
    recs, seen = [], set()
    for alloc in allocations[:2]:
        c = by_pair.get((alloc["ad_variant_id"], alloc["scope"]["scope_id"]))
        if not c or c["ad_variant_id"] in seen:
            continue
        seen.add(c["ad_variant_id"])
        media = (c["ad"] or {}).get("media_path")
        segs = tools.get_video_segments(con, c["delivery_ids"], as_of)
        if segs:
            worst = max(segs, key=lambda s: (s["playbacks_at_start"] or 0) - (s["playbacks_at_end"] or 0))
            recs.append({
                "ad_variant_id": c["ad_variant_id"],
                "element": "video opening",
                "reference": "%s–%s" % (_ms(worst["segment_start_ms"]), _ms(worst["segment_end_ms"])),
                "proposed_change": "Move the product or offer shot into this window, where playbacks fall from %s to %s."
                                   % (worst["playbacks_at_start"], worst["playbacks_at_end"]),
                "reason": "The largest drop-off in the funded video sits in this segment, so the qualifying step is shown after most viewers leave.",
                "source_id": worst["segment_report_id"],
            })
        else:
            recs.append({
                "ad_variant_id": c["ad_variant_id"],
                "element": "call to action",
                "reference": c["ad"].get("cta"),
                "proposed_change": "Keep the current copy and CTA for this placement.",
                "reason": "This variant already delivers the best confirmed %s inside the client's limit, so there is no evidence to change it."
                          % c["primary"]["name"],
                "source_id": c["ad_variant_id"],
            })
        _add_visual_evidence(recs[-1], media)
    if recs and peer:
        recs[0]["peer_benchmark"] = peer["note"]
        recs[0]["peer_evidence"] = peer["evidence"]
    return recs


def _add_visual_evidence(rec: dict[str, Any], media_path: str | None) -> None:
    """Fold what the asset actually shows into the recommendation already made.

    The caption adds to the drop-off or copy reasoning, it never replaces it: the
    numbers say where attention is lost, the frame says what was on screen there.
    """
    cap = creative_vision.caption(media_path)
    if cap:
        rec["visual_evidence"] = cap
        rec["visual_source"] = media_path.split("\n")[0].strip()
        rec["reason"] = "Visual: %s %s" % (cap, rec["reason"])
    elif creative_vision.is_video(media_path):
        rec["visual_evidence"] = creative_vision.UNAVAILABLE_VIDEO
        rec["visual_source"] = media_path.split("\n")[0].strip()
    else:
        rec["visual_evidence"] = "asset unavailable for inspection"


def evidence_refs(
        request: dict[str, Any],
        candidates: list[dict[str, Any]],
        allocations: list[dict[str, Any]],
        skipped: list[dict[str, Any]],
        comparisons_out: list[dict[str, Any]],
        recs: list[dict[str, Any]],
        ad_limits: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Every source the plan leans on, with the claim it supports."""
    refs = [{"source_id": request["case_id"],
             "detail": "$%s budget, %s objective, %s %s %s%% limit" % (
                 request["budget_usd"], request["objective"], request["secondary_metric"],
                 request["secondary_operator"], request["secondary_limit_pct"])}]
    funded_pairs = {(a["ad_variant_id"], a["scope"]["scope_id"]) for a in allocations}
    for c in candidates:
        tag = "funded" if (c["ad_variant_id"], c["scope_id"]) in funded_pairs else "considered"
        for ref in c["evidence"]:
            kind = "qualifying outcomes" if ref.startswith("outcome-report") else "secondary metric counts"
            refs.append({"source_id": ref,
                         "detail": "%s for %s in %s (%s)" % (kind, c["ad_variant_id"], c["scope_id"], tag)})
    for c in skipped:
        if c.get("skip_reason"):
            refs.append({"source_id": c["scope_id"],
                         "detail": "%s left unallocated here: %s" % (c["ad_variant_id"], c["skip_reason"])})
    for limit in ad_limits:
        if (limit["ad_id"], limit["scope_id"]) in funded_pairs and limit["max_spend_usd"] is not None:
            refs.append({"source_id": limit["limit_id"],
                         "detail": "%s capped at $%g in %s" % (limit["ad_id"], limit["max_spend_usd"], limit["scope_id"])})
    for comp in comparisons_out:
        if comp.get("comparison_id"):
            refs.append({"source_id": comp["comparison_id"], "detail": "completed comparison used to compare the arms"})
    for rec in recs:
        if rec.get("source_id"):
            refs.append({"source_id": rec["source_id"], "detail": "creative detail behind the %s recommendation" % rec["element"]})
        # The peer benchmark is evidence the plan leans on, so it belongs here too, not
        # only under the recommendation that quotes it.
        for ref in rec.get("peer_evidence") or []:
            refs.append({"source_id": ref,
                         "detail": "peer benchmark on %s, outside this case's eligible scopes and not funded"
                                   % request["success_event"]})
    out, seen = [], set()
    for r in refs:
        key = (r["source_id"], r["detail"])
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out


def rationale(
        request: dict[str, Any],
        allocations: list[dict[str, Any]],
        unallocated: float,
        fundable: list[dict[str, Any]],
        skipped: list[dict[str, Any]],
        goal: str | None = None,
) -> str:
    """Plain explanation of how the plan fits goal, budget and the secondary limit.

    `goal` is the objective in the client's own words, from their campaign brief, so the
    plan opens on what the client said they wanted rather than on a column name.
    """
    opening = "the client's %s objective" % request["objective"]
    if goal:
        opening = "the brief's stated goal, %s (%s)" % (goal[0].lower() + goal[1:], request["objective"])
    if not allocations:
        why = skipped[0]["skip_reason"] if skipped else "no delivery records in the eligible placements by the cutoff"
        return ("No placement in %s clears the evidence bar at %s, so the full $%s stays unallocated. %s. "
                "A settled result on the qualifying outcome and on %s would let this budget be committed."
                % (request["case_id"], request["as_of"], request["budget_usd"],
                   why[0].upper() + why[1:], request["secondary_metric"]))
    parts = []
    by_pair = {(c["ad_variant_id"], c["scope_id"]): c for c in fundable}
    for a in allocations:
        c = by_pair.get((a["ad_variant_id"], a["scope"]["scope_id"]))
        if not c:
            continue
        pv = c["primary"]["value"]
        parts.append("$%g to %s in %s (%s %s, %s %g%%)" % (
            a["allocation_usd"], a["ad_variant_id"], c["scope"].get("region") or c["scope_id"],
            c["primary"]["name"], ("$%g" % pv if c["primary"]["unit"] == "USD" else "%g" % pv),
            c["secondary"]["name"], c["secondary"]["value"]))
    text = ("Funding follows %s: %s. Every funded placement is eligible, "
            "within its spend cap, and confirmed %s %s%% on %s at the %s cutoff."
            % (opening, "; ".join(parts), request["secondary_operator"],
               request["secondary_limit_pct"], request["secondary_metric"], request["as_of"]))
    if unallocated:
        held = next((c["skip_reason"] for c in skipped if c.get("skip_reason")), "spend caps in the approved placements")
        text += " $%g stays unallocated because %s." % (unallocated, held)

    # Name what was considered and not funded, with the reason. Previously this appeared
    # only when budget was left over, so a plan that spent the budget in full never said
    # why the other candidates lost -- the decision was right and unauditable.
    rejected = []
    for c in skipped:
        if not c.get("skip_reason"):
            continue
        where = (c.get("scope") or {}).get("region") or c.get("scope_id")
        rejected.append("%s in %s (%s)" % (c["ad_variant_id"], where, c["skip_reason"]))
    if rejected:
        text += (" Not funded: %s." % "; ".join(rejected[:3])
                 + (" %d further placements were considered and declined on the same checks."
                    % (len(rejected) - 3) if len(rejected) > 3 else ""))
    return text


def selfcheck() -> None:
    """The design's arm count must follow the evidence, and say so when it cannot."""
    request = {"objective": "cost_per_outcome", "secondary_metric": "refund_rate",
               "secondary_limit_pct": "5"}

    # two arms, which is every case in this dataset: no gap to report
    two = {"arms": ["funded creative as it stands", "same creative edited so it X"],
           "decision_rule": "... once both arms settle."}
    _fit_arms(two, 2, "this campaign's completed comparisons", request)
    assert two["arm_count"] == 2, two
    assert "design_gap" not in two, two
    assert "both arms" in two["decision_rule"], "two arms are still both arms"

    # the records price three arms but the request names one change: the third arm
    # cannot be described without inventing a creative edit, so the gap is published
    three = {"arms": ["funded creative as it stands", "same creative edited so it X"],
             "decision_rule": "... once both arms settle."}
    _fit_arms(three, 3, "the request states a 3-arm test", request)
    assert three["arm_count"] == 2, three
    assert "priced for 3 arms" in three["design_gap"], three["design_gap"]
    assert "remaining 1" in three["design_gap"], three["design_gap"]

    # a design with two named changes needs three arms; if only two are priced, say so
    wide = {"arms": ["control", "edit A", "edit B"],
            "decision_rule": "Switch if it improves cost_per_outcome once both arms settle."}
    _fit_arms(wide, 2, "this campaign's completed comparisons", request)
    assert wide["arm_count"] == 3, wide
    assert "support" in wide["design_gap"] and "only 2" in wide["design_gap"], wide["design_gap"]
    assert "every arm" in wide["decision_rule"], \
        "with three arms the rule cannot say 'both arms'"
    assert "both arms" not in wide["decision_rule"]
    print("compose selfcheck ok")


if __name__ == "__main__":
    selfcheck()
