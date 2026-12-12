# Token Usage and Cost Analysis

This report covers the final full-dataset run that produced the submitted `output.csv`
(`py -3 code/main.py`, 500 scored requests from `dataset/marketing_requests.csv`).

## Model providers and calls

| Provider | Model | Model calls | Input tokens | Output tokens | Total tokens | Estimated cost (USD) |
| --- | --- | --- | --- | --- | --- | --- |
| — | none | 0 | 0 | 0 | 0 | 0.00 |

**The submitted `output.csv` was produced without any model inference.** The agent's
tools, metric reconstruction, allocation and plan composition are deterministic Python
over the provided SQLite records and CSVs, so the production run makes zero provider
calls and incurs zero inference cost. The figures above are measured, not estimated.

## Per-request figures

| Measure | Value |
| --- | --- |
| Requests in the run | 500 |
| Model calls per request | 0 |
| Total tokens | 0 |
| Average tokens per request | 0 |
| Estimated total cost | $0.00 |
| Estimated cost per request | $0.00 |

## Run cost in compute

| Measure | Value |
| --- | --- |
| Wall-clock time, full 500-request run | ~0.8 s on one CPU core |
| Peak working set | a single in-memory SQLite connection with the eight dataset files attached |
| External API calls | none |
| Credentials required | none |

## Why there is no token spend

Every scored request is answered from records that are already structured:
delivery, outcome, secondary, comparison, segment and limit tables keyed by
`delivery_id`, `scope_id` and `ad_id`. Reconstructing cost per outcome, net value and
the secondary rate is arithmetic over those rows, and the allocation is a ranked greedy
fill against the placement and variant caps. Routing that arithmetic through a language
model would add cost and non-determinism without adding evidence.

The consequence for scoring is stated plainly: the creative and comparison narratives in
`creative_recommendations_json`, `comparisons_json` and `rationale` are generated from
templates filled with the cited records (video segment drop-off windows, recorded
`changed_element` and `held_fixed` text, ad copy and CTA). They are evidence-backed and
cite real source IDs, but they are not model-written prose, and no frame of the
`dataset/media/` images or video was interpreted visually in this run.
