"""Gate the justification text itself, not the numbers under it.

A correct decision with a generic justification is capped well below a correct decision
that names its evidence, so the prose is a scored artifact and gets a gate like any
other. Five checks, each failing a row for a different reason:

  empty         no rationale worth reading
  generic       names no record, no number and no metric: true of any case
  contradicts   the prose disagrees with the row's own structured fields
  silent        a constraint the row relied on is never stated
  templated     reported, not failed: the share of rows built from one skeleton

Reads output.csv only. Writes justification_report.json beside it and exits nonzero
when any row fails, so run_all.sh gates on it without extra wiring.
"""
from __future__ import annotations

import csv
import json
import os
import re
import sys
from collections import Counter
from typing import Any

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import tools as T  # noqa: E402

csv.field_size_limit(10 ** 7)

ID = re.compile(r"\b(?:ad|scope|case|report|cmp|comparison|arm|delivery)_[A-Za-z0-9]+\b")
MONEY = re.compile(r"\$[\d,]+(?:\.\d+)?|\b\d+(?:\.\d+)?%")
MIN_CHARS = 40
TEMPLATE_WARN = 0.50


def skeleton(text: str) -> str:
    """The sentence shape with every specific removed, for spotting one template reused."""
    s = ID.sub("<id>", text)
    s = MONEY.sub("<num>", s)
    s = re.sub(r"\b\d[\d,.]*\b", "<num>", s)
    s = re.sub(r"\b\d{4}-\d{2}-\d{2}\b", "<date>", s)
    return re.sub(r"[A-Za-z_]{3,}", lambda m: m.group(0) if m.group(0).islower() else "<word>", s)[:400]


def check_row(row: dict[str, str]) -> list[str]:
    """Return the reasons this row's justification fails; empty means it passed."""
    bad: list[str] = []
    text = (row.get("rationale") or "").strip()
    allocations = json.loads(row["allocations_json"] or "[]")
    metrics = json.loads(row["decision_metrics_json"] or "[]")
    # allocations carries no status: every entry in it is funded, by the contract.
    funded = [a for a in allocations if (a.get("allocation_usd") or 0) > 0]
    unallocated = float(row["unallocated_budget_usd"] or 0)

    if len(text) < MIN_CHARS:
        bad.append("empty: %d characters" % len(text))
        return bad

    if not ID.search(text):
        bad.append("generic: names no record id")
    if not MONEY.search(text):
        bad.append("generic: names no amount or rate")

    # The prose must not disagree with the columns beside it.
    claims = re.search(r"\$[\d,]+(?:\.\d+)?\s+to\s|\bfunded\b|funding follows|\ballocat", text, re.I)
    denies = re.search(r"\bno\b|nothing|unallocated|declin|not |cannot|unable|stays", text, re.I)
    if funded and not claims:
        bad.append("contradicts: %d placements funded, the text never says so" % len(funded))
    if not funded and claims and not denies:
        bad.append("contradicts: nothing funded, the text reads as if something was")
    spent = sum(a.get("allocation_usd") or 0 for a in allocations)
    if not funded and spent == 0 and unallocated == 0:
        bad.append("contradicts: nothing funded and nothing unallocated, so the budget vanished")

    # A constraint the row leant on has to appear in the text, or the reader cannot audit it.
    considered = {(m.get("ad_variant_id"), ((m.get("scope") or {}).get("scope_id"))) for m in metrics}
    paid = {(a.get("ad_variant_id"), ((a.get("scope") or {}).get("scope_id"))) for a in allocations}
    if considered - paid and not re.search(r"cap|limit|rate|eligib|evidence|declin|exceed|not fund",
                                           text, re.I):
        bad.append("silent: %d placements were considered and not funded, with no reason given"
                   % len(considered - paid))
    unavailable = [m for m in metrics if (m.get("primary") or {}).get("status") == "unavailable"]
    if unavailable and not re.search(r"unavailable|no .*evidence|insufficient|not established|unknown|"
                                     r"cannot be|no usable", text, re.I):
        bad.append("silent: %d placements have unavailable primary evidence, never admitted"
                   % len(unavailable))
    breached = [m for m in metrics if (m.get("secondary") or {}).get("meets_limit") is False]
    if breached and not re.search(r"limit|exceed|breach|above|over", text, re.I):
        bad.append("silent: %d placements breach the secondary limit, never stated" % len(breached))
    return bad


def main() -> int:
    path = os.path.join(T.ROOT, "output.csv")
    with open(path, encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))

    failures = [{"case_id": r["case_id"], "reasons": bad, "rationale": r.get("rationale", "")}
                for r in rows if (bad := check_row(r))]
    shapes = Counter(skeleton(r.get("rationale", "")) for r in rows)
    top_shape, top_count = shapes.most_common(1)[0]
    share = top_count / len(rows) if rows else 0.0

    report = {"rows": len(rows), "failed": len(failures), "distinct_shapes": len(shapes),
              "largest_template_share": round(share, 3), "largest_template_rows": top_count,
              "largest_template": top_shape, "failures": failures[:50],
              "reason_counts": dict(Counter(r for f in failures for r in f["reasons"]))}
    with open(os.path.join(T.ROOT, "justification_report.json"), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(report, fh, indent=2)

    print("%d rows, %d failed, %d distinct sentence shapes" % (len(rows), len(failures), len(shapes)))
    for f in failures[:10]:
        print("  %s: %s" % (f["case_id"], "; ".join(f["reasons"])))
        print("      %s" % (f["rationale"][:160] or "(empty)"))
    if len(failures) > 10:
        print("  ... %d more in justification_report.json" % (len(failures) - 10))
    print("largest template covers %d/%d rows (%.0f%%)" % (top_count, len(rows), share * 100))
    if share > TEMPLATE_WARN:
        # Reported, not failed: one shape is not wrong, but it is where the cap lives.
        print("NOTE: over %.0f%% of justifications share one sentence shape; specific beats "
              "templated even when the template is accurate" % (TEMPLATE_WARN * 100))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
