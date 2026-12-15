# Are the Campaigns Working?

A budget-allocation agent for HackerRank Orchestrate, December 2026. Given 500 client
requests across 30 campaigns, it decides which ads to fund, in which placements, and for
how much — citing the records behind every claim and leaving unsupported spend
unallocated.

The challenge brief lives in [`problem_statement.md`](./problem_statement.md); the
submission contract in [`SUBMISSION.md`](./SUBMISSION.md).

## Result, and the honest reading of it

**43.3 / 100, rank 3278 of 3956.** As weighted contributions: chat transcript 8.3 of a
possible 10, and three 30-weight signals at roughly 50, 54 and 13.

The 13 is the whole story, and it is not a quality failure. The brief said:

> "Avoid having just deterministic or regex based code since that would lead to decrease
> in the score."

This solution has no model calls in the scored path. It is a deterministic solver, so the
two dimensions worth 60% of the code signal — agent architecture and prompt craft — had
nothing to score. HackerRank's own leaderboard data puts that architecture bucket at a
median rank of 1002, against 565 for a single agent with tools.

The engineering was not the weak link. The framing was: a well-defined problem inferred
from the data was solved, instead of the loosely-defined one that was set.

## Run it

Python 3.11 or later, standard library only. No dependencies, no API keys.

```sh
sh code/run_all.sh
```

One command. Regenerates `output.csv`, then runs every verification gate in the one order
that is safe, printing one line per step and stopping at the first failure. Place the
kickoff inputs in `dataset/` first.

`code/README.md` documents the agent in detail and ships inside `code.zip`.

## Layout

```text
code/              agent, tools and composition
  tools.py         retrieval over the seven SQLite databases
  plan.py          candidate construction and allocation
  metrics.py       primary and secondary metric reconstruction
  compose.py       the narrative output columns
  evaluation/      independent evaluator, gates, traces
  run_all.sh       every gate, one verdict
```

## What it does well

Nine verification gates pass from a cold checkout in about 15 seconds:

- **3303 matched / 0 mismatched** against `evaluation/independent.py`, which rebuilds every
  candidate from raw SQL and imports nothing from the planner.
- **13 of 13 mutations** caught. Each deliberately corrupts a submission and confirms the
  right check fires. A check that has only seen passing input proves nothing.
- **490 optimal / 0 suboptimal** allocations, tested four independent ways.
- **37/37 sample plans and 270/270 metric entries** reproduced against the supplied worked
  answers — the only oracle here not written by this solution.
- **50/50 synthetic stress cases**, each with its expected answer written before the
  allocator ran.

Three principles run through it. A record is evidence only when reported and settled by
the stated cutoff. The latest visible report supersedes earlier ones, so summing reports
double-counts a correction. And every field that cannot be supported is published as
unknown with its reason, because a plausible invented number is worse than an admitted
gap.

## Known limits

- The zero-denominator path publishes `pending` where the contract says `unavailable`.
  Zero rows in the data are affected, so it changes no output byte. Documented rather than
  fixed, and the evaluator disagrees with the planner in writing.
- `partial_window` uses a proxy — a report filed by the cutoff that has not settled —
  because the contract names no threshold, no window length and no field to measure one
  with. Used once in 500 cases. Writing a threshold would have been inventing a rule and
  presenting it as the contract's.
- The 24 videos are captioned from written descriptions, not decoded frames. No `ffmpeg`,
  so a misread asset would ship as a false citation.
- The three-arm comparison path has no real-data coverage: nothing in the 500 requests
  reaches it. `compose.selfcheck()` exercises both directions of the mismatch.

## The framing file

[RUBRIC.md](RUBRIC.md) holds the scoring weights, the brief's sentences that
constrain how to build, the architecture bucket and the three temptations that score
nothing. It did not exist until after the challenge closed, which is the single
decision behind the result above.

## What the next edition gets instead

Framing first, in the first hour, before any code:

1. Quote every requirement sentence that constrains *how* to build, not what to output.
2. Name the architecture bucket the brief rewards, and the words that say so.
3. List each artifact and the dimensions it is scored on.
4. Name the three things you will be tempted to build that score nothing.

Then: a single agent with tools — a tool-calling loop where the model chooses the tool and
when to stop, model-driven routing, bounded iterations with a hard cap, structured output
enforced by schema. Prompts shipped as files, because they are a scored artifact and not
glue. Deterministic rules kept, but for high-precision safety checks, schema validation
and fallback, layered under the reasoning rather than replacing it.

And a hard stop on the evaluator, because the instinct that more verification is free costs
the dimensions you have not built. Gates answer *did the code do what I decided*. They
never answer *was my decision right*.
