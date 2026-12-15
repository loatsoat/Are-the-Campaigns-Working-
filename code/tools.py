"""Retrieval tools over the kickoff dataset.

Every tool is read-only and returns plain dicts, so the planner and the
evaluator see exactly the same records.
"""
from collections.abc import Sequence
from typing import Any
import os
import sqlite3

def _find_dataset() -> str:
    """Locate dataset/ whether this file sits in code/ or beside the inputs.

    The repository nests the modules under code/ with dataset/ alongside it; the
    submission archive holds them flat with dataset/ placed next to them. Searching
    instead of assuming keeps one code path working in both.
    """
    here = os.path.dirname(os.path.abspath(__file__))
    for base in (os.path.dirname(here), here, os.getcwd()):
        found = os.path.join(base, "dataset")
        if os.path.isdir(found):
            return found
    return os.path.join(os.path.dirname(here), "dataset")


DATASET = _find_dataset()
ROOT = os.path.dirname(DATASET)  # where output.csv and the reports are written

_DBS = ["case_scopes", "delivery_report", "outcome_reports", "secondary_reports",
        "ads", "ad_limits", "ab_tests", "video_segment_metrics"]


def connect(dataset: str = DATASET) -> sqlite3.Connection:
    missing = [n for n in _DBS if not os.path.isfile(os.path.join(dataset, n + ".sqlite"))]
    if missing:
        # sqlite's own message names a path nobody chose and does not say what to do,
        # so say which directory was searched and what it was missing.
        raise FileNotFoundError(
            "No dataset at %s: %s not found there. Place the supplied dataset/ directory "
            "beside this code, or pass connect(dataset=...) the path to it."
            % (dataset, ", ".join(n + ".sqlite" for n in missing)))
    con = sqlite3.connect(":memory:")
    for name in _DBS:
        con.execute("attach database ? as %s_db" % name, (os.path.join(dataset, name + ".sqlite"),))
    con.row_factory = sqlite3.Row
    return con


def _q(con: sqlite3.Connection, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    return [dict(r) for r in con.execute(sql, params)]


def visible(reported_on: str | None, settles_on: str | None, as_of: str) -> bool:
    """A record counts as settled evidence only once reported and settled by the cutoff."""
    if not reported_on or reported_on > as_of:
        return False
    return not settles_on or settles_on <= as_of


# -- tools ------------------------------------------------------------------

def get_campaign_brief(campaign_id: str, dataset: str = DATASET) -> dict[str, Any] | None:
    """The client brief: goal, audience, qualifying outcome, budget, deadline."""
    ads = _BRIEF_INDEX.get(campaign_id)
    if ads is None:
        return None
    path = os.path.join(dataset, "campaign_briefs", ads + ".md")
    with open(path, encoding="utf-8") as fh:
        return {"campaign_id": campaign_id, "brief_id": ads, "text": fh.read()}


_BRIEF_INDEX = {}


def build_brief_index(con: sqlite3.Connection, dataset: str = DATASET) -> dict[str, Any]:
    """Map campaign_id -> brief filename by matching the campaign's brand."""
    names = [f[:-3] for f in os.listdir(os.path.join(dataset, "campaign_briefs")) if f.endswith(".md")]
    norm = {}
    for n in names:
        norm[n.replace("-", "").replace("_", "").lower()] = n
    for row in _q(con, "select distinct campaign_id, brand from ads_db.ads where ad_source='campaign'"):
        low = (row["brand"] or "").lower()
        # "&" is spelled out in some brief names (barnes-and-noble) and dropped in others (att)
        keys = ["".join(ch for ch in low.replace("&", sub) if ch.isalnum()) for sub in ("and", "")]
        hit = next((norm[k] for k in keys if k in norm), None)
        if hit is None:
            cands = {v for k, v in norm.items() for key in keys if key and (key.startswith(k) or k.startswith(key))}
            hit = cands.pop() if len(cands) == 1 else None
        if hit:
            _BRIEF_INDEX[row["campaign_id"]] = hit
    return dict(_BRIEF_INDEX)


def get_case_scopes(con: sqlite3.Connection, case_id: str) -> list[dict[str, Any]]:
    """Markets, audiences and placements approved for this case, with spend limits."""
    return _q(con, "select * from case_scopes_db.case_scopes where case_id=? order by scope_id", (case_id,))


def get_ads(con: sqlite3.Connection, campaign_id: str) -> list[dict[str, Any]]:
    """The client's own ad variants for this campaign."""
    return _q(con, "select * from ads_db.ads where campaign_id=? order by ad_id", (campaign_id,))


def get_peer_ads(con: sqlite3.Connection, campaign_id: str) -> list[dict[str, Any]]:
    """Peer/competitor creatives referenced alongside this campaign."""
    return _q(con, "select * from ads_db.ads where campaign_id=? and ad_source!='campaign' order by ad_id",
              (campaign_id,))


def get_peer_deliveries(con: sqlite3.Connection, ad_id: str, as_of: str) -> list[dict[str, Any]]:
    """A peer ad's deliveries by the cutoff, wherever they ran.

    Peer placements sit outside every case scope, so they are looked up by ad rather
    than by scope. Benchmark evidence only; nothing here can be funded.
    """
    return _q(con, "select * from delivery_report_db.delivery_report where ad_id=? "
                   "and delivery_date<=? order by delivery_id", (ad_id, as_of))


def get_deliveries(con: sqlite3.Connection, scope_ids: Sequence[str], as_of: str) -> list[dict[str, Any]]:
    """Delivery records in the given scopes that had run by the cutoff."""
    if not scope_ids:
        return []
    marks = ",".join("?" * len(scope_ids))
    return _q(con, "select * from delivery_report_db.delivery_report where scope_id in (%s) "
                   "and delivery_date<=? order by delivery_id" % marks, tuple(scope_ids) + (as_of,))


def get_outcome_reports(con: sqlite3.Connection, delivery_ids: Sequence[str]) -> list[dict[str, Any]]:
    if not delivery_ids:
        return []
    marks = ",".join("?" * len(delivery_ids))
    return _q(con, "select * from outcome_reports_db.outcome_reports where delivery_id in (%s) "
                   "order by report_id" % marks, tuple(delivery_ids))


def get_secondary_reports(con: sqlite3.Connection, delivery_ids: Sequence[str]) -> list[dict[str, Any]]:
    if not delivery_ids:
        return []
    marks = ",".join("?" * len(delivery_ids))
    return _q(con, "select * from secondary_reports_db.secondary_reports where delivery_id in (%s) "
                   "order by report_id" % marks, tuple(delivery_ids))


def get_ad_limits(con: sqlite3.Connection, scope_ids: Sequence[str], as_of: str) -> list[dict[str, Any]]:
    """Ad-and-placement spend caps in force at the cutoff."""
    if not scope_ids:
        return []
    marks = ",".join("?" * len(scope_ids))
    return _q(con, "select * from ad_limits_db.ad_limits where scope_id in (%s) and effective_on<=? "
                   "and reported_on<=? order by limit_id" % marks, tuple(scope_ids) + (as_of, as_of))


def get_ab_tests(con: sqlite3.Connection, delivery_ids: Sequence[str], as_of: str) -> list[dict[str, Any]]:
    """Completed comparisons whose arms touch these deliveries and that had reported by the cutoff."""
    if not delivery_ids:
        return []
    marks = ",".join("?" * len(delivery_ids))
    ids = [r["comparison_id"] for r in _q(
        con, "select distinct comparison_id from ab_tests_db.ab_tests where delivery_id in (%s) "
             "and reported_on<=?" % marks, tuple(delivery_ids) + (as_of,))]
    if not ids:
        return []
    marks2 = ",".join("?" * len(ids))
    return _q(con, "select * from ab_tests_db.ab_tests where comparison_id in (%s) "
                   "order by comparison_id, arm_id" % marks2, tuple(ids))


def get_video_segments(
        con: sqlite3.Connection,
        delivery_ids: Sequence[str],
        as_of: str,
) -> list[dict[str, Any]]:
    """Segment-level playback and CTA counts for video deliveries."""
    if not delivery_ids:
        return []
    marks = ",".join("?" * len(delivery_ids))
    return _q(con, "select * from video_segment_metrics_db.video_segment_metrics where delivery_id in (%s) "
                   "and reported_on<=? order by delivery_id, segment_start_ms" % marks,
              tuple(delivery_ids) + (as_of,))


def observed_timing(con: sqlite3.Connection, delivery_ids: Sequence[str], metric: str) -> tuple[int, int]:
    """Measurement window and reporting lag this campaign actually shows, in days.

    Used to judge whether a proposed test could settle before a review date, instead of
    assuming a constant. Falls back to dataset-wide medians when the case shows neither.
    """
    import datetime
    import statistics

    if not delivery_ids:
        return 7, 5
    marks = ",".join("?" * len(delivery_ids))
    windows = [r["window_days"] for r in _q(
        con, "select window_days from secondary_reports_db.secondary_reports "
             "where delivery_id in (%s) and metric=?" % marks, tuple(delivery_ids) + (metric,))
        if r["window_days"]]
    lags = []
    for r in _q(con, "select dr.delivery_date dd, o.reported_on ro "
                     "from delivery_report_db.delivery_report dr "
                     "join outcome_reports_db.outcome_reports o on o.delivery_id=dr.delivery_id "
                     "where dr.delivery_id in (%s) and o.stage='outcome'" % marks, tuple(delivery_ids)):
        if r["dd"] and r["ro"]:
            try:
                days = (datetime.date.fromisoformat(r["ro"]) - datetime.date.fromisoformat(r["dd"])).days
            except ValueError:
                continue
            if days >= 0:
                lags.append(days)
    return (max(windows) if windows else 7,
            int(statistics.median(lags)) if lags else 5)
