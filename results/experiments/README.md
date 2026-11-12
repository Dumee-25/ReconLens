# Experiment runs

Each folder is one run of one pipeline, written by `python -m app.cli evaluate ... --out`. The name is `<pipeline>-<dataset checksum>-<UTC start time>`.

| File | Contents |
|---|---|
| `run.json` | Pipeline, dataset checksum, generator seed, settings, model and prompt fingerprint, time, token counts |
| `metrics.json` | The scorer's full report |
| `summary.csv` | One flat row of the headline figures |
| `per_invoice.csv` | The scorer's decision for every invoice |
| `predictions.jsonl` | The findings the pipeline produced |
| `model_reviews.jsonl` | For the LLM pipelines: the model's raw reply for each invoice, the records it was shown, and what the validator accepted or rejected |

## Development runs

These were run on the **development split** (`"held_out_split": false` in `run.json`) while the pipelines were being adjusted. They are kept as a record of how the design changed, not as benchmark results.

| Run | What it is |
|---|---|
| `hybrid-896913a0-20261110T225634Z` | Hybrid, first escalation policy: the model decided the missing-PO flag itself. It dropped the flag on 12 of 15 invoices that really had no PO. |
| `hybrid-896913a0-20261110T232536Z` | Hybrid, second policy: a missing-PO flag stands unless the model names a PO that code verifies. One model call failed at the output-token limit. |
| `hybrid-896913a0-20261111T024313Z` | Hybrid, third and final policy: model price and quantity claims must also survive the arithmetic check. Most replies came from the cache, so its run time is not representative. |
| `llm-896913a0-20261111T024444Z` | LLM-only, all 599 development invoices. No failed calls, but precision 14.3% and recall 44.7%. |

## Held-out test runs

These were run once on the **test split** (`"held_out_split": true`) with the code frozen at commit `d052599`. The test split was not looked at before this.

| Run | What it is |
|---|---|
| `rules-69e0162d-20261111T053919Z` | Rules only. |
| `hybrid-69e0162d-20261111T055502Z` | Hybrid, model seed 0. |
| `hybrid-69e0162d-20261111T060042Z` | Hybrid, model seed 1. |
| `hybrid-69e0162d-20261111T072257Z` | Hybrid, model seed 2. This run was interrupted twice and resumed from the reply cache, so its run time is not representative. |
| `llm-69e0162d-20261111T190243Z` | LLM-only, model seed 0. |
| `llm-69e0162d-20261111T204312Z` | LLM-only, model seed 1. |
| `llm-69e0162d-20261111T222034Z` | LLM-only, model seed 2. |

The three hybrid runs gave identical findings. The LLM-only runs with seeds 1 and 2 were identical to each other and differed from seed 0 on 7 invoices. Of the hybrid runs, only `hybrid-69e0162d-20261111T060042Z` made nearly all its calls fresh; the other two resumed from cached replies, so their run times are not representative.

All model runs used `qwen3:8b` through Ollama on a laptop GPU. All data is synthetic.
