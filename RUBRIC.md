# RUBRIC.md

The framing file. Written before code, answered to by every later decision. The
December 2026 submission scored 43.3 because this file did not exist until after
the challenge closed.

## 1. The weights

```
Final = 0.10 x Chat Transcript + 0.30 x Interview + 0.30 x Output CSV + 0.30 x Code ZIP
```

Each signal is 0-100. December's actual contributions, which sum to the published
total exactly: chat 8.3, interview 15.0, output 16.1, code 3.9 = 43.3.

| Signal | Weight | Dec raw | What moving it to 70 is worth |
|---|---|---|---|
| Code ZIP | 30% | ~13 | **+17.1** |
| Interview | 30% | ~50 | +6.0 |
| Output CSV | 30% | ~54 | +4.8 |
| Chat transcript | 10% | ~83 | +0.0 (already above 70) |

Code ZIP decomposes: agent architecture 30%, prompt and tool craft 30%, robustness
25%, engineering rigor 15%. Only what is observable in the source counts — README
claims, comments describing intent and unused imports score nothing.

**The lesson in one line:** a dimension at zero costs more than a dimension at 80
instead of 95. Never leave a signal unaddressed.

## 2. Sentences in the brief that constrain how you build

Not what to output — how to build it. Each is a scored item.

> "Build an agent that recommends which ads to fund, where to run them, and how to
> split the budget." — [problem_statement.md:7](problem_statement.md#L7)

The deliverable is an agent. Not a solver, not a pipeline, not a report.

> "Avoid having just deterministic or regex based code since that would lead to
> decrease in the score." — Challenge Overview, Requirements

Stated outright, in the requirements, not buried in a rubric.

> "List the model providers and model names used, the number of model calls, and the
> input and output token counts." — [problem_statement.md:104](problem_statement.md#L104)

This is the one that settles it. A required report on your model calls presupposes
model calls. December's `evaluation/usage_report.md` reports **0 calls, 0 tokens** —
a conforming report whose content is proof the deliverable was not built.

> "Write and run evals for the whole agent. Check what evidence it retrieved, whether
> its comparisons support its claims, and whether the final decision stayed within the
> client's limits." — [problem_statement.md:12](problem_statement.md#L12)

The evaluator judges an agent's retrieval and reasoning. An evaluator checking a
deterministic function's arithmetic answers a different question.

## 3. The architecture bucket, and the words that choose it

**Single agent with tools and retrieval.** The brief says "agent" in the first
sentence of what to build, and requires a per-model call and token report.

From edition 1, 1,349 scored submissions:

| Architecture | Best | Avg | Median | Top 10 |
|---|---|---|---|---|
| Single agent with tools or RAG | 1 | 592 | 565 | 7 |
| Graph or state-machine workflow | 2 | 351 | 296 | 1 |
| Explicit multi-stage or multi-agent | 3 | 468 | 378 | 2 |
| Single prompt or single model agent | 77 | 872 | 942 | 0 |
| ML models / trained classifiers | 46 | 877 | 893 | 0 |
| **Deterministic rule pipeline** | 17 | 933 | **1002** | **0** |

The bucket sets the ceiling before line one. December sat in the bottom row. The
top submissions still used deterministic rules — for high-precision safety checks,
schema validation and fallback, layered under model reasoning, never replacing it.

## 4. Each artifact and the dimensions it is scored on

| Artifact | Scored on | Earned by |
|---|---|---|
| `code.zip` | Agent architecture 30%, prompt and tool craft 30%, robustness 25%, engineering rigor 15% | A model in the decision path; prompt files the code reads; caps, retries, schema validation, fallback; multi-file layout, type hints, env-var secrets |
| `output.csv` | Decision correctness and justification quality | Specific evidence named per row; no row contradicting its own status field |
| Interview | Technical depth 40%, judgment 25%, clarity 20%, honesty 15% | Own decisions in your own words ("I chose, I rejected, I measured"); numbers ready; one named defect |
| Chat transcript | Direction 35%, specificity 25%, iteration 25%, safety awareness 15% | Directing the agent, not narrating it |

## 5. Three things I will be tempted to build that score nothing

1. **More verification gates.** Nine passing gates scored ~54 on output and ~13 on
   code. Gates answer "did the code do what I decided", never "was my decision
   right". Two implementations by one author share one reading of the spec.
2. **A second independent implementation.** 3,303 self-agreeing comparisons proved
   consistency, not correctness, and detected nothing about building the wrong
   artifact.
3. **A polished README describing the architecture.** Only what is observable in the
   source counts. A file describing an agent is not an agent — and `tools.json` sat
   in this repo unread by any code, which is the same failure in miniature.

## 6. Commitments for the next run

- Hour 18 is a wall for evaluator work, regardless of how interesting it has become.
- An agent exists before correctness matters: one request, one model call, one tool
  call, one row, one CSV, one zip, by hour 4.
- Every shipped prompt artifact is read by the code that runs, with a test that fails
  if it drifts.
- One adversarial pass in a session that has never seen the design, asking which
  stated requirement is unmet.
