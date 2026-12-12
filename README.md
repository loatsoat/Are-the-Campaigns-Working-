# Are the Campaigns Working?

A marketing budget allocation agent and its evaluator. Given a client brief, a cutoff
date, a budget, a primary objective and a limit on a second metric, it recommends which
ad variants to fund, in which approved placements, and for how much — leaving
unsupported spend unallocated with a stated reason.

The run is deterministic: no model inference, no network calls, no credentials.

## Pipeline

| Module | Responsibility |
| --- | --- |
| `code/tools.py` | Read-only retrieval over the campaign databases. One cutoff rule everywhere: a record is evidence only once reported **and** settled by `as_of`. |
| `code/metrics.py` | Rebuilds the primary metric (cost per outcome, net value, confirmed outcomes) and the secondary rate from delivery-level records. Restated reports supersede earlier ones rather than being summed twice. |
| `code/plan.py` | Builds one candidate per (ad, eligible placement) and allocates greedily, best supported option first. |
| `code/compose.py` | Composes the comparison, creative and evidence columns from the records actually cited. |
| `code/creative_vision.py` | One caption per still creative asset, written from looking at the file. Read at run time; no vision API is called. |
| `code/intent.py` | What the request asked for: the test directive in its own words, the brief's stated goal, and peer campaigns as benchmarks. |
| `code/main.py` | Orchestrator. Writes one plan per scored request. |

### Allocation rules

- A candidate is fundable only with a **confirmed** primary value and a secondary metric
  **confirmed to meet** the client's limit. Pending, unavailable or breaching evidence
  leaves the money unallocated with a reason, never a guess.
- A placement's `max_spend_usd` is a **budget shared by every variant running there**,
  drawn down as allocations are made — not a per-ad cap. Per-variant caps come from the
  ad limit records.
- `net_value` requests are ranked **per dollar of observed spend**, which is how
  placements that ran on different budgets are compared.
- Signed contribution per qualifying outcome is read from the request text or from the
  reason on the ad's spend limit when the request publishes one.
- A proposed test states the **hypothesis the request named**, in the request's own
  words, and keeps the generic template where none is named. No request names its two
  arms, so the arms are the funded creative against an edit of it rather than an invented
  pair.
- Test timing is judged against a **review date the request actually names**. Where none
  is named `fits_deadline` is `null`, not `false`: `decision_deadline` is when the funding
  call is due, not when the test must report. Three requests name a review date that falls
  after `decision_deadline`, which is how the two were told apart.
- Peer ads are **benchmarks, never candidates**. Every peer delivery lands outside the
  case scopes, so a peer cannot be funded by construction; where one is measurable on the
  client's own qualifying outcome it is cited beside the recommendation.
- The rationale opens on the **campaign brief's stated goal**, in the client's own words.
- Creative recommendations cite **what the asset shows** alongside the drop-off window.
  The caption adds to the numeric reasoning and never replaces it: the segment counts say
  where attention is lost, the frame says what was on screen there. Assets that could not
  be inspected say so rather than being guessed at.
- Where a request publishes a per-arm test price, the proposed comparison carries its
  cost, the budget available after rollout, and whether it fits that budget and any
  stated review date. A test's cost never reduces `unallocated_budget_usd`, which the
  contract computes from the rollout allocations alone.
- "Full-budget alternative" requests book **at most one** placement, on a projection:
  whole outcomes from historical outcomes per ad dollar, rounded down, less the
  reservation price, and only when that is positive.
- `allocated + unallocated == budget`, exactly, in every case.

## Evaluator

`code/evaluation/main.py` runs six checks per case and writes one verdict each:

| Check | Verifies |
| --- | --- |
| `budget_balance` | allocated + unallocated equals the request budget exactly |
| `constraint_compliance` | funded placements are eligible, within placement and variant caps, and confirmed inside the secondary limit |
| `evidence_backing` | every funded placement and reported metric is recomputed from the cited source records |
| `comparison_validity` | completed comparisons cite recorded comparison and arm IDs visible at the cutoff; proposed tests state what is held fixed and the decision rule |
| `completeness` | contract columns present, JSON arrays well formed, rationale populated |
| `test_feasibility` | where the request publishes a per-arm test price, the cost, the budget available after rollout and the budget verdict re-derive from the request text, and no test cost has been deducted from `unallocated_budget_usd` |

Four scripts keep the evaluator honest:

- `code/evaluation/test_checks.py` breaks a submission seven ways and asserts that the
  right check fires each time. Checks that only ever pass their own output prove nothing.
  The two test-cost mutations run against the full submission, because every request that
  publishes a test price sits outside the sample set.
- `code/evaluation/compare_samples.py` compares a sample run against the published worked
  plans. It currently reproduces **37/37 plans and 270/270 decision metric values and
  statuses** exactly.
- `code/evaluation/trace_case.py` prints a hand-verifiable trace for any case: the request
  text, the parsed contribution terms and the regex that found them, every candidate with
  its spend, metrics and efficiency, the greedy fill step by step with the budget remaining
  after each, and the final split. It halts on a parsed value absent from its source text,
  a negative remaining budget, or a constraint marked as met whose value is outside the
  limit. It narrates the real pipeline and halts if its walk disagrees with what
  `plan.allocate` produced, so the trace cannot drift from the code it describes.
- `code/evaluation/eval_independent.py` recomputes every published metric from the raw
  tables while importing **nothing** from the planner: its own connection, join path,
  regexes and arithmetic. A bug in a shared helper cannot pass both sides. It reports
  **3261 matched, 0 mismatched**, and refuses to recompute the 20 reservation
  projections rather than re-derive the planner's own assumption and call that
  agreement; those are listed, not counted as matches.

## Running it

The input dataset is not published here. Place it at `dataset/` beside `code/`, then:

```sh
python code/main.py                      # 500 scored requests -> output.csv
python code/main.py --sample             # 37 sample requests  -> sample_run.csv
python code/evaluation/compare_samples.py # sample run vs the published worked plans
python code/evaluation/main.py           # six evals -> evaluation.md, eval_results.json, validation_report.csv
python code/evaluation/test_checks.py    # negative tests for the six checks
python code/evaluation/trace_case.py case_36 case_59   # step-by-step allocation trace
python code/evaluation/eval_independent.py # recompute output.csv from the raw tables -> mismatch_report.json
python code/evaluation/eval_independent.py --selfcheck  # assert the restatement and limit rules
```

Requires Python 3 and its standard library only.

## Status

All 500 scored cases pass all six checks, and an independent recomputation from the raw
tables agrees with every published metric it can derive. Eight deliberate mutations each
fire the check they should. The full run takes about 0.8 s on
one core.

Two cases are fully unallocated by design: one where every variant sits at 93% against a
`>= 94%` floor, and one where neither reservation pays back its price.

All 16 cases in the two families without a published worked plan (6 inline-contribution,
10 reservation) have been traced step by step with no halt condition triggered.

### Known limits

- The inline-contribution and reservation request families have no published worked plan
  to validate against; those cases rest on the arithmetic stated in the request text.
- `evidence_backing` recomputes through the same candidate builder as the planner, so a
  bug in that shared function would pass both. `eval_independent.py` and the sample
  comparison are the independent checks on it; the check itself still shares the code.
  It found one such bug: an unknown outcome count was being carried into the arithmetic
  as zero, publishing a net value of exactly minus the spend for evidence that did not
  exist yet. Fixed at the root, in `metrics.outcome_evidence`.
- No **video** frame is interpreted visually. Extracting the frame at the drop-off
  timestamp needs `ffmpeg`, which was not available, so those recommendations rest on
  segment counts alone and say so. The 32 still assets behind funded ads were each looked
  at once and captioned; the captions are written descriptions of what is in the frame,
  not a computation, so a misread asset would ship as a false citation.
- Five requests (`case_50`, `case_138`, `case_426`, `case_433`, `case_459`) carry their
  test terms in `ad_limits.reason` rather than in the question text, two of them with a
  choice between mutually exclusive slots. The price scan keys on the question text, so
  it finds none of them. This is a known gap, not a wrong answer.
- Nothing re-runs `trace_case.py` or `eval_independent.py` as a gate, so a change to
  `plan.py` could make this file's claims stale without failing anything.
- Generated prose has no automated check. Two grammar defects reached `output.csv` and
  were caught only by reading it; no test here reads English.
