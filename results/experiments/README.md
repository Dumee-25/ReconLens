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

## These are development runs

Everything here so far was run on the **development split** (`"held_out_split": false` in `run.json`) while the pipelines were being adjusted. They are kept as a record of how the design changed, not as benchmark results. The held-out test split has not been scored.

| Run | What it is |
|---|---|
| `hybrid-896913a0-20261110T225634Z` | Hybrid, first escalation policy: the model decided the missing-PO flag itself. It dropped the flag on 12 of 15 invoices that really had no PO. |
| `hybrid-896913a0-20261110T232536Z` | Hybrid, second policy: a missing-PO flag stands unless the model names a PO that code verifies. One model call failed at the output-token limit. |

Both used `qwen3:8b` through Ollama on a laptop GPU. All data is synthetic.
