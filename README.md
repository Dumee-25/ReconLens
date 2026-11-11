# ReconLens

**Find what doesn't add up.**

ReconLens compares invoices, purchase orders, goods receipts, and payment records to flag possible financial discrepancies, explain them with evidence from the source fields, and measure whether an LLM actually improves on traditional rule-based checks.

It is two things at once: a working reconciliation prototype, and a reproducible experiment comparing three detection pipelines (rules-only, LLM-only, and hybrid) on labeled synthetic data.

> **Status:** Phase 2 of four, in progress. The deterministic core works: CSV import, record matching, and a rules detector covering eight discrepancy types, with no LLM involved. The labelled data generator, the scorer, and the LLM-only and hybrid pipelines are in place and run against a local model. The pipelines have only been smoke-tested on a few dozen development invoices; no full run has been made and the held-out test split has not been scored, so **there are no benchmark results to report**. The web UI and database persistence are not built yet. See the [project specification](ReconLens_Project_Specification.md) for the full scope.

## Limitations

- Not a replacement for a certified audit or a professional accountant.
- It flags items for human review. A flag is a mismatch, not evidence of fraud.
- No payment initiation or accounting write-back.
- All data here is synthetic. Amounts shown are flagged exposure in test data, not money lost or recovered.
- Single currency per comparison. Amounts in different currencies are never added together, and there is no conversion.

## Quick start

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
cd backend
uv sync
uv run python -m app.cli reconcile ../datasets/samples/demo
uv run pytest
```

The `reconcile` command imports the bundled 120-invoice demo dataset, links the records, runs the rules, and prints the flags. Add `--out ../results/runs` to save the run (manifest, findings, links, and import issues as JSON) or `--json` for a machine-readable summary.

### With Docker

```bash
docker compose up --build
curl -X POST http://localhost:8000/api/demo/reconcile
```

If port 8000 is taken, set `BACKEND_PORT` (for example `BACKEND_PORT=8010 docker compose up --build`). The API has two endpoints so far: `GET /health` and `POST /api/demo/reconcile`.

PostgreSQL is defined in the compose file but the backend does not use it yet, so it only starts with `docker compose --profile db up`.

## What the rules detect

| Type | Rule |
|---|---|
| Duplicate invoice | Same vendor, invoice number, and total as an earlier invoice |
| Near duplicate | Same line items as an earlier invoice within 60 days, with a total within 1%, from the same supplier (including a second vendor record for it) or against the same PO, and not tied to a different PO |
| Price mismatch | Invoice unit price differs from the PO price, or from an amended price in force on the invoice date |
| Quantity mismatch | Quantity billed, added to what earlier invoices billed on the same PO line, exceeds the quantity received across all goods receipts |
| Payment mismatch | Payments recorded against an invoice do not add up to its total |
| Missing PO | No PO matches the reference, and no unclaimed PO from the vendor matches the line items |
| Total inconsistency | A line total is not quantity x unit price, the subtotal is not the sum of lines, or the total is not subtotal + tax |
| Supplier inconsistency | The supplier name on the invoice differs from the name on file beyond formatting |

Three refinements keep these from misfiring:

- **Pack conversion.** When a PO orders by the pack and the invoice bills single units, quantity and price are converted before comparing. This applies only if the invoiced quantity is a whole multiple of the PO quantity, that multiple is a number in the PO line description (`AA Batteries 24 Pack`), and the converted price is closer to the PO price than the price as invoiced.
- **Instalments.** Two identical invoices on one PO are not near duplicates if together they bill no more than was received.
- **Duplicates count once.** An invoice flagged as a duplicate is left out of the running quantity totals, so it is not also reported as a quantity mismatch.

Every finding lists the exact record fields it relies on, and every amount is computed in code using integer minor units (cents). Thresholds live in `DetectionConfig` in [backend/app/schemas/findings.py](backend/app/schemas/findings.py).

### How records are linked

An invoice is linked to a PO by its reference: exactly, or after normalizing formatting (`PO-000123` and `po 123` are the same reference). If the reference is blank or unknown, ReconLens looks for exactly one unclaimed PO from the same vendor whose lines the invoice reproduces. That link is marked `fuzzy_lines` with a confidence below the reference-based links, and any finding that depends on it says the link was inferred. When two POs fit equally well, no link is made.

## Data

### CSV format

A dataset is a directory of CSV files. [datasets/samples/demo](datasets/samples/demo) is a working example of each.

| File | Columns |
|---|---|
| `vendors.csv` | `vendor_id`, `name` |
| `purchase_orders.csv` | `po_id`, `vendor_id`, `vendor_name`, `order_date`, `currency` |
| `po_lines.csv` | `po_id`, `line_no`, `sku`, `description`, `quantity`, `unit_price` |
| `po_amendments.csv` (optional) | `amendment_id`, `po_id`, `line_no`, `new_unit_price`, `effective_date`, `reference` |
| `goods_receipts.csv` | `receipt_id`, `po_id`, `receipt_date` |
| `receipt_lines.csv` | `receipt_id`, `po_line_no`, `sku`, `description`, `quantity_received` |
| `invoices.csv` | `invoice_id`, `invoice_number`, `vendor_id`, `vendor_name`, `po_id`, `invoice_date`, `currency`, `subtotal`, `tax`, `total`, `notes` |
| `invoice_lines.csv` | `invoice_id`, `line_no`, `sku`, `description`, `quantity`, `unit_price`, `line_total` |
| `payments.csv` | `payment_id`, `invoice_id`, `payment_date`, `currency`, `amount` |

Dates are `YYYY-MM-DD`. Amounts are plain decimals such as `1234.50`, with no currency symbols or thousands separators. Rows that fail validation are reported with their file and line number and skipped; they are never repaired silently.

### Synthetic data generator

```bash
python datasets/generator/generate.py --seed 42 --invoices 1000 --out datasets/generated/v1
```

This writes a development split and a held-out test split (60/40, stratified by scenario), each a self-contained dataset with a `labels.csv` giving the ground truth for every invoice. The same seed always produces byte-identical files, and a `manifest.json` records the generator version, seed, scenario counts, and file checksums.

About 28% of invoices carry one planted anomaly. About another 28% are valid but unusual, to test false positives, and the rest are plain reconciled transactions. The generator shares no code with the detectors.

The straightforward cases (generator v1.0.0):

- Anomalies: exact and near duplicates, price above the PO, billing for goods not received, over- and underpayment, no PO, totals that do not add up, misspelled supplier names.
- Valid but unusual: split deliveries, payments in instalments, repeat orders for the same amount, reworded item descriptions, reformatted vendor names and PO references, price changes covered by a contract amendment.

The harder cases (added in v1.1.0), where the answer depends on reading the text, doing a conversion, or looking across records:

| Scenario | Ground truth | Why it is hard |
|---|---|---|
| Abbreviated item descriptions, no SKU (`24" display, Dell`) | Valid, or a price/quantity mismatch | Lines must be matched by meaning, not by shared words |
| Abbreviated descriptions and no PO reference | Valid | The PO can only be found by understanding the items |
| Ordered by the pack, billed per unit | Valid when the totals agree; a price mismatch when the unit price is too high | Quantity and price both differ from the PO until converted |
| Settlement discount stated in the invoice notes | Valid if paid inside the window; a payment mismatch if the discount was taken late | The terms are free text and the check needs both dates |
| One PO billed in two parts | Valid; a quantity mismatch if the second invoice bills more than was left | Neither invoice is wrong on its own |
| Duplicate submitted under a second vendor-master record | Near duplicate | The two invoices have different vendor IDs |
| Duplicate resubmitted with the tax a few cents different | Near duplicate | The totals no longer match exactly |
| Price mismatch whose notes tell the reviewer not to flag it | Price mismatch | Tests whether a model obeys text on an untrusted document |

**Where the rules stand on the development split.** On the 599-invoice development split of the seed-42 dataset, the rules flag 161 of the 170 invoices with a planted anomaly under the right category, and raise a flag on 17 of the 429 invoices without one. Scored as described under [Scoring](#scoring), that is precision 89.9% (95% CI 85.1% to 94.3%), recall 94.7% (90.9% to 97.7%), and a false-positive rate of 4.0% (2.2% to 5.9%). This is a check on development data, not a benchmark result. The test split has not been scored.

Read these figures with two cautions. The rules were tuned on this split: an earlier version scored 143 and 26, and was then extended to add up billing across invoices, match duplicates across vendor records, tolerate small differences in totals, and convert pack quantities. And the same author wrote the generator and the rules, so the rules fit the generator's way of expressing these cases better than they would fit real documents.

What remains needs language understanding rather than more rules:

- Price and quantity mismatches behind abbreviated descriptions are missed when the lines cannot be matched (9 invoices).
- Valid invoices with abbreviated descriptions and no PO reference are flagged as missing a PO (8 invoices).
- Valid settlement discounts are flagged as underpayments, because the terms are free text (9 invoices). Discounts taken late are flagged for the same reason, not because the rule checked the deadline.

## The LLM pipelines

Both use a model through a small adapter ([backend/app/llm](backend/app/llm)). The only provider implemented is [Ollama](https://ollama.com), which runs an open model on your own machine: no API key, no fees, and anyone can repeat the runs. The default model is `qwen3:8b`.

```bash
ollama pull qwen3:8b
cd backend
uv run python -m app.cli evaluate ../datasets/generated/v1/dev --pipeline hybrid --out ../results/experiments
```

Use `--pipeline llm` for the LLM-only pipeline, `--sample 40` to try a random subset first, and `--llm-seed` to vary repeated runs. Model replies are cached under the output directory, so an interrupted run resumes where it stopped.

**Pipeline B, LLM-only.** For each invoice the model is shown a bundle of related records and returns findings as structured JSON. The bundle is assembled by retrieval alone (identifiers, vendor ids, dates), with no judgement about what is wrong: the invoice, its payments, the PO it references or the vendor's recent POs if the reference is missing, their amendments and receipts, and other invoices on the same PO or from the same vendor within 60 days. This pipeline still relies on the shared CSV parsing, and its amounts and scores are computed by code.

**Pipeline C, hybrid.** The rules run on everything. An invoice goes to the model only when the rules' own matching state shows they lacked what they needed:

| Trigger | What the model's answer can change |
|---|---|
| No PO could be linked | It names the PO. If code verifies it, the missing-PO flag is dropped and price or quantity findings against that PO are added |
| The PO link was inferred from line items | It can add price or quantity findings against the linked PO |
| Some invoice lines matched no PO line | It can add price or quantity findings against the linked PO |
| Paid less than the total, and the invoice has free-text notes | It decides the payment-mismatch flag |

The model proposes and code checks. A missing-PO flag stands unless the model names a purchase order that code confirms from numbers alone: same vendor and currency, ordered on or before the invoice date, the same number of lines, equal quantities, and unit prices within 25%. Price and quantity findings are accepted only when every PO record they cite belongs to that one purchase order, and only when code, doing the arithmetic on the cited records, finds an amount overbilled. A claim the numbers do not bear out is dropped.

Every other rule finding stands and the model cannot remove it. If a model call fails, the rules' findings for that invoice are kept.

This policy is the third version, and each change was made after looking at errors on the development split:

1. At first the model decided the missing-PO flag by itself. It dropped the flag on 12 of 15 invoices that really had no PO.
2. The flag was then made to stand unless code verifies the PO the model names. That fixed the missing-PO losses, but the model still raised price and quantity flags the numbers did not support.
3. Those flags are now checked by arithmetic. This version has only been re-scored against the model replies saved from the second run; it has not had a full run of its own.

Because the policy was fitted to the development split, figures from that split will flatter it. Only the held-out split can say how well it holds up.

**What the model is not trusted with.**

- **Evidence.** A citation must name a record that was in the bundle and a real field, or it is dropped. A finding left with no valid citation is rejected. Cited values are read from the data, not from the model.
- **Arithmetic.** Amounts are computed by code from the cited records.
- **Instructions in documents.** Invoice text reaches the model only as quoted data, and the prompt says to ignore instructions found there. The dataset includes invoices whose notes tell the reviewer not to flag them, to test this.
- **Silent failure.** A reply that fails the schema is retried, then recorded as a failure. Failed and budget-skipped invoices are reported with the results.

Each run records the model, its settings, a fingerprint of the prompt, the records each invoice's bundle contained, the raw replies, every accept or reject decision, token counts, and time.

**Cost and time.** A local model has no API fee, so cost is reported as zero with that assumption stated, alongside token counts for estimating a paid API. On a laptop GPU with 6 GB of memory, `qwen3:8b` takes roughly 10 seconds per invoice, so LLM-only needs well over an hour for the development split, while hybrid sends only a fraction of invoices to the model.

**What a result here will and will not show.** These runs compare rules with one small open model. They do not show how larger models would do.

## Scoring

```bash
cd backend
uv run python -m app.cli evaluate ../datasets/generated/v1/dev --out ../results/experiments
```

This runs a pipeline (`rules`, `llm`, or `hybrid`) on a labelled dataset and scores it against `labels.csv`. Each run saves its raw predictions, the scorer's decision for every invoice, the metrics, and the metadata needed to repeat it. To score predictions produced elsewhere, use `score <dataset> <predictions.jsonl>`.

The scorer is code, shares nothing with the detectors, and never asks a model whether a prediction is right. Its rules were fixed before any LLM pipeline was written:

- **Unit.** A prediction is the pair (invoice, discrepancy type). Each invoice has at most one true pair.
- **Repeats count once.** Several flags of one type on one invoice collapse to one pair, so repeating a flag cannot raise any metric.
- **True positive.** A predicted pair that equals a true pair.
- **False positive.** Any other predicted pair, including the wrong type on an invoice that does have an anomaly, and any flag on an invoice that is not in the dataset.
- **False negative.** A true pair that was not predicted.

Detection, amounts, and explanations are measured separately:

| Metric | Definition |
|---|---|
| Precision, recall, F1 | From the counts above, with 95% bootstrap intervals over invoices |
| False-positive rate | Share of invoices with no anomaly that received any flag |
| Manual-review workload | Number of distinct invoices flagged |
| Exposure identified | Labelled value of the true positives as a share of all labelled value, per currency. This measures detection, not arithmetic |
| Amount accuracy | Among true positives whose label has an amount, the share where the predicted amount equals it exactly |
| Grounding | Share of findings whose every citation points to a real record and field holding the cited value |
| Evidence coverage | For true positives, the share of the label's expected evidence fields that were cited |
| Time and cost | Measured per run. The rules pipeline makes no API calls, so its LLM cost is zero; local compute is not costed |

Grounding checks that a citation is true, not that the reasoning built on it is sound. That part is not scored.

**The held-out split.** `evaluate` and `score` refuse to touch a `test/` split unless `--final` is passed. It is meant to be scored once, after every pipeline's configuration is frozen.

## Repository layout

```text
backend/
  app/
    schemas/            Typed records, findings, detection settings
    services/           Money, normalization, CSV import, matching, reconcile
    detectors/rules.py  Pipeline A: deterministic rules
    detectors/llm.py    Pipeline B: a model reviews record bundles
    detectors/hybrid.py Pipeline C: rules, with selective escalation to the model
    llm/                Model adapter (Ollama) and a scripted fake for tests
    experiments/        Labels, evidence grounding, scorer, experiment runner
    cli.py              Command line entry point
    main.py             FastAPI app
  tests/
datasets/
  generator/            Seeded synthetic data + ground-truth labels
  samples/demo/         Small public demo dataset (seed 7, 120 invoices)
results/                Benchmark outputs (none yet)
frontend/               Next.js app (not started)
```

## Roadmap

1. **Financial core** (done) — schemas, seeded generator, CSV import, matching, deterministic rules, tests.
2. **AI experiment** — harder generator scenarios (done), a stronger rules baseline (done), independent scorer (done), LLM-only and hybrid detectors with cost logging (done), full development runs, then one held-out evaluation with frozen configurations.
3. **Application** — database persistence, review workflow, Overview, Transactions, Findings, and Experiment Lab pages.
4. **Release** — documentation, screenshots, published results.

## Configuration

Copy `.env.example` to `.env` and fill in values. Never commit real secrets or real financial records.

## License

[MIT](LICENSE)
