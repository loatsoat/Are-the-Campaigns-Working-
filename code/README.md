# Are the Campaigns Working? — marketing budget allocation agent

Reads the kickoff inputs under `dataset/`, decides which ad variants to fund in which
approved placements and for how much, and writes one allocation record per scored
request to `output.csv`.

## Setup

Python 3.11 or later (developed and run on 3.13). Standard library only.

```sh
pip install -r requirements.txt
```

The scored pipeline (`main.py` and the gates under `evaluation/`) needs nothing
installed: it is stdlib-only and uses no API keys or credentials. The single
dependency in `requirements.txt` is for `agent.py`, the model-driven slice, which
calls the Anthropic API and reads its credential from `ANTHROPIC_API_KEY`. No
credential is read, stored or logged anywhere else.

Place the supplied kickoff inputs in a `dataset/` directory beside this README, so that
`dataset/marketing_requests.csv` and the eight `dataset/*.sqlite` files resolve.

## Reproduce

```sh
sh run_all.sh
```

That is the whole command. It regenerates `output.csv` and then runs every gate in the
one order that is safe, printing one line per step and stopping at the first failure:

```
PASS: plan (output.csv, 500 rows)
PASS: evaluation (500/500)
PASS: independent check (3261 matched, 0 mismatched, 20 not recomputable)
PASS: sample oracle (37/37 plans, 270/270 metric entries)
PASS: traces (500 cases narrated, no halts)
PASS: mutations (12 violations fire the right check)
PASS: evaluation (restored) (500/500)
ALL PASS in 20s
```

The order matters and the script enforces it rather than asking a reader to remember it.
`test_checks.py` corrupts a submission on purpose and overwrites `eval_results.json` and
`validation_report.csv` as it goes, so it never runs last: the clean evaluation is re-run
after it, by the script. `eval_independent.py` exits 0 even when it finds a mismatch --
reporting the mismatch is its job, not failing -- so the script reads
`mismatch_report.json` and fails the run itself. Set `PYTHON=` to choose an interpreter;
otherwise the first of `python3`, `python`, `py` on the path is used.

For the submitted CSV alone, without the gates:

```sh
python main.py
```

(On Windows with the Python launcher, `py -3 main.py`.) Writes `output.csv` (500 rows
plus header) and `extraction_report.json` next to this README, in about one second on one
core. The full `run_all.sh` sequence takes about 20 seconds for all 500 cases.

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
restatement and undefined-metric rules. `python compose.py`, `python test_feasibility.py`
and `python intent.py` each self-check the parsing and reconciliation they are
responsible for.

Five scripts check the evaluator rather than the plan:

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
  count was being carried into the arithmetic as zero. It also checks the `pending` versus
  `unavailable` status, which the field guide defines in words: a report filed but not
  settled, or filed without a number, is a result still expected, while `unavailable` is
  for a report that is not there or a denominator of zero.
- `python evaluation/eval_efficiency.py` asks the question the six checks do not: is this
  the best split the constraints allow, or just a consistent one? For each case it
  rebuilds the fundable set from raw SQL, then tests four things -- that no unfunded
  placement with room beats a funded one, that money is left over only when everything
  fundable is capped out, that the plan reaches what a separately written best-rate-first
  optimiser reaches, and that no transfer between two placements at any of five step
  sizes improves the objective. It also refuses to compare an infeasible plan, so a cap
  violation cannot pass as a high score. **490 optimal, 0 suboptimal**, and 10 declined:
  a full-budget reservation is a choice between whole alternatives, not a split, so it
  has no frontier to compare. Writes `efficiency_report.json`.
- `python evaluation/stress_allocator.py` runs fifty adversarial cases the dataset does
  not contain -- zero budget, every candidate blocked, efficiencies identical to ten
  decimals, a variant cap under the budget, and three variants drawing down one
  placement's cap -- with the expected allocation written before the allocator runs.
  **50/50 match.** The harness was checked against itself by stating the tie-break
  backwards and the draw-down as independent caps, which produces 15 mismatches, so a
  pass means something. Writes `stress_test_report.json`.
- `python evaluation/test_checks.py` corrupts a submission thirteen ways and asserts the
  right check fires each time. A check that only ever sees passing input proves nothing.

`python evaluation/trace_case.py case_36 case_59` prints a hand-verifiable trace of any
case: the request text, the parsed terms and the regex that found them, every candidate
with its metrics, and the greedy fill step by step. It narrates the real pipeline and
halts if its own walk disagrees with what the allocator produced.

`python evaluation/make_traces.py` writes one such trace per scored case into
`evaluation/traces/`, 500 files, and exits nonzero if any case halted. `run_all.sh` runs
it as a gate. None halted.

## Nondeterminism

None. Deterministic tie-breaking by `ad_variant_id` ascending, then `scope_id`
ascending. Same input produces identical output.

No model is called at any point: there is no inference in the run, no network access and
no randomness, so `output.csv` is a pure function of the inputs. `evaluation/usage_report.md`
records zero model calls, zero tokens and zero cost, measured rather than estimated.

Checked rather than asserted: running the command above from a different directory
produced an `output.csv` byte-identical to the submitted one (SHA-256
`27fdb17501c119e7...`).

## Known limits

- Six requests (`case_50`, `case_88`, `case_138`, `case_426`, `case_433`, `case_459`)
  state their test terms in `ad_limits.reason` rather than in the request text, two of
  them with a choice between mutually exclusive slots. These are read from the signed
  quote, identified by the sentence stating the result-date arithmetic; superseded quotes
  in the same case are ignored. A per-arm price is multiplied by an arm count derived
  from the records -- a count the request states, else this campaign's own completed
  comparisons, else the two arms of the proposed design -- and each priced comparison
  publishes `arm_count` with the `arm_count_basis` that produced it. The proposed design
  names one arm per change the request states plus a control, so its arm count follows
  the request rather than a number chosen in advance; where the priced count and the
  named changes disagree, the design publishes `design_gap` saying which arms cannot be
  specified and why, instead of inventing a creative edit to fill one. Every recorded
  comparison in this dataset runs two arms and every request names one change, so no
  case reports a gap; the reconciliation is checked by `python compose.py`.
- The evaluator imports nothing from the solution: `evaluation/independent.py` rebuilds
  the evidence from raw SQL, so a bug in the planner's candidate builder cannot pass both
  sides. `evaluation/trace_case.py` is the exception and deliberately so -- it narrates
  the real pipeline and halts when its own walk disagrees with what the allocator
  produced, which only works if it calls that code.
- No video frame is interpreted visually; extracting the frame at a drop-off timestamp
  needs `ffmpeg`, which was unavailable. The 32 still assets behind funded ads were each
  inspected once and captioned, and those captions are written descriptions rather than a
  computation, so a misread asset would ship as a false citation.
- `partial_window` has no contract-stated threshold. The field guide says the value
  "covers part of the measurement window" and names no fraction, no window length and no
  field to measure one with, so the planner uses a proxy: a value is `partial_window`
  when some report for the same placement was filed by the cutoff but had not settled,
  and `confirmed` otherwise. That proxy can be wrong in both directions -- a value
  genuinely covering part of a window with nothing in flight is called `confirmed` -- and
  it never suppresses a value, since a `partial_window` entry still carries its number
  and its limit check. Used in 1 of 500 cases (`case_189` / `ad_140` / `scope_415`). The
  taxonomy audit behind this bullet is `taxonomy_audit.json`, which is generated and is
  not part of this archive.
