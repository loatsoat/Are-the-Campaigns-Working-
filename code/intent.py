"""What the request actually asked for, the client's own goal, and peer benchmarks.

Three inputs the plan previously ignored:

* the test directive in the request text, so a proposed comparison states the client's
  hypothesis instead of a generic "test the creative opening";
* the campaign brief's stated goal, so the rationale opens on the client's own words;
* peer ads, which are benchmarks and never candidates -- they deliver only into
  unscoped placements, so they can never be funded by construction.
"""
import sqlite3
from typing import Any
import re

import metrics
import tools

# Directives, most specific first. Each captures the clause naming what to test.
_DIRECTIVES = (
    (re.compile(r"tests?\s+whether\s+([^.?]+)", re.I), "whether %s"),
    (re.compile(r"\btests?\s+that\s+((?!tests?\b)[^.?]+?)(?=\s+only if\b|[.?])", re.I), "%s"),
    (re.compile(r"\b(?:A/B\s+)?tests?\s+of\s+([^.?]+?)(?=\s+only if\b|[.?])", re.I), "%s"),
    (re.compile(r"\btests?\s+for\s+(?!ad_)((?:the|a|an)\s[^.?]+?)(?=\s+only if\b|[.?])", re.I), "%s"),
)
_NAMED_AD = re.compile(r"\btests?\s+for\s+(ad_\d+)", re.I)
_CONDITION = re.compile(r"only if\s+([^.?]+)", re.I)
# "Propose one follow-up A/B test on the rollout-ready creative" names no hypothesis.
_GENERIC = re.compile(r"\btests?\s+on\s+the\s+rollout-ready\s+creative", re.I)


def directive(question: str | None) -> dict[str, Any] | None:
    """The hypothesis the request asked for, or None when it names none.

    Returns the clause as written, not a paraphrase, so the proposed comparison can be
    checked against the sentence it came from.
    """
    text = question or ""
    out = {}
    for pattern, shape in _DIRECTIVES:
        m = pattern.search(text)
        if m:
            clause = re.sub(r"\s+", " ", m.group(1)).strip().rstrip(",")
            if not clause or _GENERIC.search(m.group(0)):
                continue
            out = {"hypothesis": shape % clause, "quoted": clause}
            break
    ad = _NAMED_AD.search(text)
    if ad:
        out["named_ad"] = ad.group(1)
    cond = _CONDITION.search(text)
    if cond:
        out["condition"] = re.sub(r"\s+", " ", cond.group(1)).strip()
    # A named ad or a stated precondition is a directive even with no hypothesis:
    # it fixes which creative is tested and when the test is worth running at all.
    return out or None


_BRIEF_TITLE = re.compile(r"^#\s*(.+?)\s*[·|]\s*(.+?)\s*$", re.M)
_BRIEF_ABOUT = re.compile(r"##\s*What the campaign is about\s*\n+(.+?)\n", re.S)


def brief_goal(campaign_id: str) -> tuple[str | None, str | None]:
    """(goal, about) from the client's own brief, or (None, None) when it has neither."""
    brief = tools.get_campaign_brief(campaign_id)
    if not brief:
        return None, None
    title = _BRIEF_TITLE.search(brief["text"])
    about = _BRIEF_ABOUT.search(brief["text"])
    return (title.group(2) if title else None,
            re.sub(r"\s+", " ", about.group(1)).strip() if about else None)


def _detail(ad: dict[str, Any]) -> str:
    """Name the field the quoted creative detail came from, so the citation is checkable."""
    for field, label in (("cta", "call to action"), ("ad_copy", "ad copy")):
        value = (ad.get(field) or "").strip()
        if value:
            return "%s reads %r" % (label, value[:110] + ("..." if len(value) > 110 else ""))
    return "creative text is not recorded"


def peer_benchmark(con: sqlite3.Connection, request: dict[str, Any], as_of: str) -> dict[str, Any] | None:
    """The best peer result on this client's own qualifying outcome, or None.

    Peer ads sit in the same campaign under a different brand and deliver only into
    unscoped placements, so they are evidence about what works and never a candidate
    for funding. Nothing here touches the allocation.
    """
    peers = tools.get_peer_ads(con, request["campaign_id"])
    best = None
    for ad in peers:
        rows = tools.get_peer_deliveries(con, ad["ad_id"], as_of)
        ids = [d["delivery_id"] for d in rows]
        if not ids:
            continue
        spend = sum(d["spend_usd"] or 0.0 for d in rows)
        count, status, refs = metrics.outcome_evidence(
            tools.get_outcome_reports(con, ids), request["success_event"], as_of)
        if not count or status != "confirmed":
            continue
        rate = round(spend / count, 2)
        if best is None or rate < best["cost_per_outcome_usd"]:
            best = {"peer_ad_id": ad["ad_id"], "peer_brand": ad["brand"],
                    "outcomes": count, "spend_usd": round(spend, 2),
                    "cost_per_outcome_usd": rate,
                    "creative_detail": _detail(ad),
                    "evidence": refs[:4]}
    if best:
        best["note"] = ("Peer %s (%s) reached %d confirmed %s at $%g each on $%g of observed spend, "
                        "whose %s. Consider testing a similar approach. Peer "
                        "placements are outside this case's eligible scopes and are not funded."
                        % (best["peer_ad_id"], best["peer_brand"], best["outcomes"],
                           request["success_event"], best["cost_per_outcome_usd"],
                           best["spend_usd"], best["creative_detail"]))
    return best


def selfcheck() -> None:
    """The directive parser is the load-bearing new logic; prove what it does and does not match."""
    assert directive("Propose a test that gives buyers a size cue earlier.")["hypothesis"] == \
        "gives buyers a size cue earlier"
    assert directive("Design a comparison that tests whether a concrete cost-ownership example "
                     "makes the offer clearer.")["hypothesis"] == \
        "whether a concrete cost-ownership example makes the offer clearer"
    assert directive("Recommend an A/B test of a clearer booking cue.")["hypothesis"] == \
        "a clearer booking cue"
    # a generic ask states no hypothesis and must not invent one
    assert directive("Propose one follow-up A/B test on the rollout-ready creative.") is None
    assert directive("Fund the approved rollout placements.") is None
    # a named ad with a precondition is a directive even with no hypothesis
    d = directive("Recommend a follow-up creative test for ad_46 only if the current cohort "
                  "has a settled count of zero.")
    assert d["named_ad"] == "ad_46" and "hypothesis" not in d
    assert d["condition"] == "the current cohort has a settled count of zero"
    print("intent selfcheck ok")


if __name__ == "__main__":
    selfcheck()
