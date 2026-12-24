# ReconLens

**Find what doesn't add up.**

ReconLens compares invoices, purchase orders, goods receipts, and payment records to flag possible financial discrepancies, explain them with evidence from the source fields, and measure whether an LLM actually improves on traditional rule-based checks.

It is two things at once: a working reconciliation prototype, and a reproducible experiment comparing three detection pipelines (rules-only, LLM-only, and hybrid) on labeled synthetic data.

> **Status:** Phases 1 to 3 of four are complete; the release (phase 4) is in progress. The deterministic core works: CSV import, record matching, and a rules detector covering eight discrepancy types. The labelled data generator, the scorer, and the LLM-only and hybrid pipelines are in place, and all three pipelines have been scored once on the held-out test split with one small local model; see [Results](#results). The web application is built: load or upload data, analyse it, review findings against the source records, export, and compare the recorded benchmark runs; see [The application](#the-application). A demo video and the release write-up are still to do. See the [project specification](ReconLens_Project_Specification.md) for the full scope.

![A price mismatch, with the cited fields marked in the invoice and the purchase order](docs/screenshots/finding-detail.png)

## Limitations

- Not a replacement for a certified audit or a professional accountant.
- It flags items for human review. A flag is a mismatch, not evidence of fraud.
- No payment initiation or accounting write-back.
- All data here is synthetic. Amounts shown are flagged exposure in test data, not money lost or recovered.
- Single currency per comparison. Amounts in different currencies are never added together, and there is no conversion.

## Quick start

### The app, with Docker

```bash
docker compose up --build
```

Then open <http://localhost:3000>, go to **Data**, and choose **Load demo dataset and analyse**. This starts PostgreSQL, the API on port 8000 and the web app on port 3000. If a port is taken, set `BACKEND_PORT` or `FRONTEND_PORT` (for example `BACKEND_PORT=8010 FRONTEND_PORT=3010 docker compose up --build`).

The rules pipeline needs nothing else. The hybrid and LLM-only pipelines call [Ollama](https://ollama.com) on your machine, so they only work if it is running there with the model pulled.

### The app, without Docker

Requires Python 3.11+, [uv](https://docs.astral.sh/uv/) and Node.js 20+. In one terminal:

```bash
cd backend
uv sync
uv run uvicorn app.main:app --port 8000
```

In another:

```bash
cd frontend
npm install
npm run dev
```

Then open <http://localhost:3000>. Run this way, the backend keeps its data in a SQLite file under `data/`, so no database server is needed. If the API is not on port 8000, put its address in `frontend/.env.local` as `NEXT_PUBLIC_API_URL=http://localhost:8010`.

### The command line

```bash
cd backend
uv sync
uv run python -m app.cli reconcile ../datasets/samples/demo
uv run pytest
```

The `reconcile` command imports the bundled 120-invoice demo dataset, links the records, runs the rules, and prints the flags. Add `--out ../results/runs` to save the run (manifest, findings, links, and import issues as JSON) or `--json` for a machine-readable summary.

## The application

| Page | What it does |
|---|---|
| **Data** | Load the demo dataset or upload CSV files, see rows that were rejected and why, and run a pipeline over an import. Model pipelines run in the background with a progress count |
| **Overview** | Invoices processed and flagged, flagged exposure per currency, review progress, flags by type and by month, vendors with the most flags, run time and model cost |
| **Transactions** | Every invoice, searchable and filterable, with the PO it was linked to and how. Opening one shows the invoice beside its PO, receipts and payments |
| **Findings** | Flags in priority order. Opening one shows the explanation, the exact fields it cites marked in the source records, and the reviewer actions |
| **Experiment Lab** | The recorded benchmark runs compared on the same data, a drilldown into each run's failure cases, and a form to launch a new run |
| **Reports** | Findings and evidence as CSV or JSON, the review history as CSV, and what is needed to repeat the analysis |
| **Settings** | Detection thresholds and the model's address, name and call budget |

The screenshots show the bundled synthetic demo dataset with a few sample reviews added.

**Overview**

![Overview page: invoices processed and flagged, flagged exposure, review progress and charts](docs/screenshots/overview.png)

**Experiment Lab**, showing the recorded held-out runs

![Experiment Lab: precision, recall and F1 for the rules, hybrid and LLM-only runs](docs/screenshots/experiment-lab.png)

<details>
<summary>Findings and Transactions</summary>

![Findings page: flags in priority order with their review status](docs/screenshots/findings.png)

![Transactions page: each invoice with its linked purchase order and flags](docs/screenshots/transactions.png)

</details>

A few decisions worth knowing:

- **Review history is append-only.** Confirm, Dismiss, Needs investigation and Reopen each add a row with the reviewer's name, the previous status and the time. Nothing is edited or deleted.
- **An analysis is never silently partial.** If a model pipeline cannot reach the model, the analysis is marked failed with the error. If only some calls fail, it completes and says how many invoices kept their rules result.
- **Each analysis records the settings it used.** Changing a threshold affects later analyses only.
- **The held-out split cannot be run from the Lab.** It lists the published runs from [results/experiments](results/experiments) read-only, and launches new runs only on development data. Runs launched from the app are saved under `data/`, not into the published results.
- **Uncertain links are labelled.** A PO link inferred from line items is shown as uncertain wherever it appears.
- **There are no user accounts.** The reviewer types their name. This is a prototype for a single trusted user, not a multi-user system.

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

**Where the rules stand on the development split.** On the 599-invoice development split of the seed-42 dataset, the rules flag 161 of the 170 invoices with a planted anomaly under the right category, and raise a flag on 17 of the 429 invoices without one. Scored as described under [Scoring](#scoring), that is precision 89.9% (95% CI 85.1% to 94.3%), recall 94.7% (90.9% to 97.7%), and a false-positive rate of 4.0% (2.2% to 5.9%). This is a check on development data, not a benchmark result; the held-out figures are under [Results](#results).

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
3. Those flags are now checked by arithmetic. This is the version that was frozen and scored on the held-out split.

Because the policy was fitted to the development split, figures from that split will flatter it. Only the held-out split can say how well it holds up.

**What the model is not trusted with.**

- **Evidence.** A citation must name a record that was in the bundle and a real field, or it is dropped. A finding left with no valid citation is rejected. Cited values are read from the data, not from the model.
- **Arithmetic.** Amounts are computed by code from the cited records.
- **Instructions in documents.** Invoice text reaches the model only as quoted data, and the prompt says to ignore instructions found there. The dataset includes invoices whose notes tell the reviewer not to flag them, to test this.
- **Silent failure.** A reply that fails the schema is retried, then recorded as a failure. Failed and budget-skipped invoices are reported with the results.

Each run records the model, its settings, a fingerprint of the prompt, the records each invoice's bundle contained, the raw replies, every accept or reject decision, token counts, and time.

**Cost and time.** A local model has no API fee, so cost is reported as zero with that assumption stated, alongside token counts for estimating a paid API. On a laptop GPU with 6 GB of memory, `qwen3:8b` takes roughly 15 seconds per invoice it reviews, and longer for invoices with many related records. LLM-only reviews every invoice; hybrid sends only a fraction of them to the model.

## Results

All three pipelines were scored once on the held-out test split of the seed-42 dataset: 401 invoices, 114 with a planted anomaly. The code was frozen at commit `d052599` before the split was touched. The model is `qwen3:8b` running locally through Ollama.

| | Rules | Hybrid | LLM-only |
|---|---|---|---|
| True positives | 107 | 109 | 44 to 45 |
| False positives | 11 | 3 | 243 to 245 |
| False negatives | 7 | 5 | 69 to 70 |
| Precision | 90.7% (85.0 to 95.7) | 97.3% (94.1 to 100.0) | 15.3% (15.2 to 15.6 across runs) |
| Recall | 93.9% (88.8 to 98.2) | 95.6% (91.4 to 99.1) | 38.9% (38.6 to 39.5 across runs) |
| F1 | 92.2% (88.4 to 95.7) | 96.5% (93.7 to 98.7) | 22.0% (21.8 to 22.4 across runs) |
| False-positive rate | 3.5% (1.4 to 5.7) | 1.0% (0.0 to 2.3) | 35.4% (35.2 to 35.5 across runs) |
| Invoices flagged for review | 117 | 112 | 165 |
| Amount accuracy on true positives | 100% | 100% | 85% |
| Findings with valid citations | 100% | 100% | 100% |
| Model calls per run | 0 | 49 | 401 |
| Tokens per run, in / out | none | 139k / 14k | 976k / 63k |
| Time per run | 0.2 s | about 20 min | about 100 min |
| API cost | USD 0 | USD 0 (local) | USD 0 (local) |

Brackets for rules and hybrid are 95% bootstrap intervals over invoices. Rules ran once. Hybrid and LLM-only each ran three times with model seeds 0, 1 and 2. The three hybrid runs produced identical findings. The LLM-only runs with seeds 1 and 2 were identical to each other and differed from seed 0 on 7 invoices; the table gives the mean and the range, and each run's own interval is in its `metrics.json`. No model call failed in any run. Only one hybrid run made nearly all its calls fresh (48 of 49), and its time is the one quoted; the other two resumed from cached replies.

**What the hybrid changed.** Compared with rules alone on this split, it removed all 4 false missing-PO flags and 3 of 6 false payment flags, and it found 4 price or quantity mismatches hidden behind abbreviated descriptions. It also lost 2 true findings: invoices where a settlement discount was taken late. The rules flag every short payment, the model was asked to judge the discount, and it accepted both without the dates being checked. This weakness was seen on the development split and left in place when the configuration was frozen.

**What neither caught.** Three mismatches behind abbreviated descriptions, and 2 valid early-payment discounts that were still flagged.

**Why LLM-only did badly.** The pipeline ran cleanly and every finding cited real records, so this is the model's judgement, not a broken run. A third of its false positives (84 of about 245) are claims that an invoice's totals do not add up when they do. Most of the rest are quantity, duplicate and price flags on ordinary invoices such as part-billings and the first invoice of a duplicate pair.

**What this does and does not show.**

- The comparison is between rules and one small open model on a laptop. It says nothing about how larger models would do alone or inside the hybrid.
- The data is synthetic and the same author wrote the generator, the rules and the hybrid policy. The rules fit the generator's way of expressing these cases better than they would fit real documents.
- The hybrid policy and the rules were tuned on the development split. The test split was scored once, afterwards, and the hybrid's figures there (precision 97.3%, recall 95.6%) are close to its development figures (96.5%, 97.6%).
- With 114 anomalous invoices the intervals are wide. Hybrid and rules overlap on recall; the gain in precision is clearer but its intervals also touch.
- Cost is zero only because inference is local. Token counts are given so a paid API can be estimated.

Every run is saved under [results/experiments](results/experiments), including each model reply and what the validator did with it.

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
    services/           Money, normalization, CSV import, matching, reconcile,
                        storage, read models for the UI, the Experiment Lab
    database/           Tables and sessions (SQLite by default, PostgreSQL via DATABASE_URL)
    api/                HTTP endpoints for the application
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
results/experiments/    Saved runs: development and held-out test
frontend/               Next.js app: the seven pages above
docs/screenshots/       Images used in this README
data/                   Local state, created on first run and not committed
```

## Roadmap

1. **Financial core** (done) — schemas, seeded generator, CSV import, matching, deterministic rules, tests.
2. **AI experiment** (done) — harder generator scenarios (done), a stronger rules baseline (done), independent scorer (done), LLM-only and hybrid detectors with cost logging (done), full development runs (done), one held-out evaluation with frozen configurations (done).
3. **Application** (done) — database persistence, CSV upload, review workflow with history, export, and the Overview, Transactions, Findings, Experiment Lab, Reports, Data and Settings pages.
4. **Release** (in progress) — documentation (done), screenshots (done), demo video, publication and write-up.

## Configuration

Docker Compose reads `.env`; copy `.env.example` to start one. Run directly, the backend needs no configuration. Never commit real secrets or real financial records.

| Variable | Used by | Meaning |
|---|---|---|
| `DATABASE_URL` | backend | A PostgreSQL URL. Unset, the backend uses SQLite under `data/` |
| `RECONLENS_DATA_DIR` | backend | Where local state is kept. Default `data/` |
| `LLM_MODEL`, `LLM_BASE_URL` | backend | The model and Ollama address used until changed on the Settings page |
| `RECONLENS_CORS_ORIGINS` | backend | Comma-separated origins allowed to call the API. Unset, any port on localhost is allowed |
| `NEXT_PUBLIC_API_URL` | frontend | Where the browser finds the API. Default `http://localhost:8000` |
| `BACKEND_PORT`, `FRONTEND_PORT` | Docker Compose | Host ports |

## License

[MIT](LICENSE)
