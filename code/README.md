# Are the Campaigns Working? — marketing budget allocation agent

Reads the kickoff inputs under `dataset/`, decides which ad variants to fund in which
approved placements and for how much, and writes one allocation record per scored
request to `output.csv`.

## Setup

Python 3.11 or later (developed and run on 3.13). Standard library only.

```sh
pip install
```

Nothing to install: there are no third-party dependencies, no requirements file, no
lockfile, and no environment variables. The `pip install` line above is a no-op kept
only because setup instructions were asked for. No API keys or credentials are used or
needed.

Place the supplied kickoff inputs in a `dataset/` directory beside this README, so that
`dataset/marketing_requests.csv` and the eight `dataset/*.sqlite` files resolve.

## Reproduce

```sh
python main.py
```

(On Windows with the Python launcher, `py -3 main.py`.)

Writes `output.csv` (500 rows plus header) and `extraction_report.json` next to this
README. Runs in about one second on one core.

## How comparisons are used

Completed comparisons recorded in `ab_tests` and visible at the cutoff are reconstructed
per arm and reported in `comparisons_json` with the metric each arm actually reached, so
a recorded experiment — not a guess — is what justifies preferring one variant. Those
same per-placement metrics drive the allocation: candidates are ranked by the client's
own objective (cost per outcome ascending; net value per dollar of observed spend;
confirmed outcomes descending), and each one is checked against the client's secondary
limit before it can be funded, so a variant that would breach the limit is skipped
regardless of how efficient it looks.

Every funded request also carries one proposed follow-up comparison. Where the request
names what it wants tested, the proposal states that hypothesis in the request's own
words; otherwise it keeps a generic edit-the-opening template rather than inventing
specificity. Where the request publishes a per-arm test price, the proposal carries the
cost, the budget left after the rollout, and whether both fit — and a test cost never
reduces `unallocated_budget_usd`, which the contract computes from rollout allocations
alone.

## Evaluator

`python evaluation/main.py` runs six checks over `output.csv` and writes one verdict per
scored case to `evaluation/evaluation.md`, plus `eval_results.json` and
`validation_report.csv`.

| Check | Verifies |
| --- | --- |
| `budget_balance` | allocated plus unallocated equals the request budget exactly |
| `constraint_compliance` | funded placements are eligible, inside placement and variant caps, and confirmed within the secondary limit |
| `evidence_backing` | every funded placement and reported metric recomputes from the cited source records |
| `comparison_validity` | completed comparisons cite real comparison and arm IDs visible at the cutoff; proposed tests state what is held fixed and the decision rule |
| `completeness` | contract columns present, JSON arrays well formed, rationale populated |
| `test_feasibility` | stated test cost, budget available after rollout and the budget verdict re-derive from the request text, and no test cost was deducted from `unallocated_budget_usd` |

All 500 scored cases pass all six. The evidence behind every check is rebuilt by
`evaluation/independent.py`, which queries the SQLite files directly and imports nothing
from the solution, so a bug in the planner's candidate builder cannot reproduce on both
sides. `python evaluation/independent.py` runs its own self-check on the visibility,
restatement and undefined-metric rules.

Three scripts check the evaluator rather than the plan:

- `python evaluation/compare_samples.py` runs the 37 published sample requests and
  compares them to the published worked plans. It reproduces **37/37 plans and 270/270
  decision metric values and statuses** exactly. This is the strongest external check on
  the solution, because the expected answers were not written by it.
- `python evaluation/eval_independent.py` recomputes every published metric straight from
  the SQLite tables while importing **nothing** from the agent: its own connection, join
  path, regexes and arithmetic. It is a separate code path by construction, so a bug in a
  shared helper cannot pass both sides. It reports **3261 matched, 0 mismatched**, and
  declines to recompute 20 reservation projections rather than re-derive the agent's own
  assumption and call that agreement. It found one real bug this way: an unknown outcome
  count was being carried into the arithmetic as zero.
- `python evaluation/test_checks.py` corrupts a submission eleven ways and asserts the
  right check fires each time. A check that only ever sees passing input proves nothing.

`python evaluation/trace_case.py case_36 case_59` prints a hand-verifiable trace of any
case: the request text, the parsed terms and the regex that found them, every candidate
with its metrics, and the greedy fill step by step. It narrates the real pipeline and
halts if its own walk disagrees with what the allocator produced.

`evaluation/traces/` holds one such trace per scored case, 500 files, generated by that
script. No case halted.

## Nondeterminism

None. Deterministic tie-breaking by `ad_variant_id` ascending, then `scope_id`
ascending. Same input produces identical output.

No model is called at any point: there is no inference in the run, no network access and
no randomness, so `output.csv` is a pure function of the inputs. `evaluation/usage_report.md`
records zero model calls, zero tokens and zero cost, measured rather than estimated.

Checked rather than asserted: running the command above from a different directory
produced an `output.csv` byte-identical to the submitted one (SHA-256
`02fc09121dcc2981...`).

## Known limits

- Six requests (`case_50`, `case_88`, `case_138`, `case_426`, `case_433`, `case_459`)
  state their test terms in `ad_limits.reason` rather than in the request text, two of
  them with a choice between mutually exclusive slots. These are read from the signed
  quote, identified by the sentence stating the result-date arithmetic; superseded quotes
  in the same case are ignored. Two arms are assumed throughout, which is true of every
  request here and is not checked.
- The evaluator imports nothing from the solution: `evaluation/independent.py` rebuilds
  the evidence from raw SQL, so a bug in the planner's candidate builder cannot pass both
  sides. `evaluation/trace_case.py` is the exception and deliberately so -- it narrates
  the real pipeline and halts when its own walk disagrees with what the allocator
  produced, which only works if it calls that code.
- No video frame is interpreted visually; extracting the frame at a drop-off timestamp
  needs `ffmpeg`, which was unavailable. The 32 still assets behind funded ads were each
  inspected once and captioned, and those captions are written descriptions rather than a
  computation, so a misread asset would ship as a false citation.
