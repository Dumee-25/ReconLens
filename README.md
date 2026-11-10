# ReconLens

**Find what doesn't add up.**

ReconLens compares invoices, purchase orders, goods receipts, and payment records to flag possible financial discrepancies, explain them with evidence from the source fields, and measure whether an LLM actually improves on traditional rule-based checks.

It is two things at once: a working reconciliation prototype, and a reproducible experiment comparing three detection pipelines (rules-only, LLM-only, and hybrid) on labeled synthetic data.

> **Status:** Phase 1 of four. The deterministic core works: CSV import, record matching, and a rules detector covering eight discrepancy types, with no LLM involved. The LLM and hybrid pipelines, the benchmark, the web UI, and database persistence are not built yet, so **there are no benchmark results to report**. See the [project specification](ReconLens_Project_Specification.md) for the full scope.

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
| Near duplicate | Same vendor, line items, and total as an earlier invoice within 60 days, with a different number and not tied to a different PO |
| Price mismatch | Invoice unit price differs from the PO price, or from an amended price in force on the invoice date |
| Quantity mismatch | Billed quantity exceeds the quantity received across all goods receipts |
| Payment mismatch | Payments recorded against an invoice do not add up to its total |
| Missing PO | No PO matches the reference, and no unclaimed PO from the vendor matches the line items |
| Total inconsistency | A line total is not quantity x unit price, the subtotal is not the sum of lines, or the total is not subtotal + tax |
| Supplier inconsistency | The supplier name on the invoice differs from the name on file beyond formatting |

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

**Where the rules stand on the development split.** On the 599-invoice development split of the seed-42 dataset, the rules flag 143 of the 170 invoices with a planted anomaly under the right category, and raise a flag on 26 of the 429 invoices without one. This is a sanity check on development data by the same author who wrote the generator, not a benchmark result. The test split has not been scored.

Some of what the rules miss needs language understanding (abbreviated descriptions, discount terms). Some could be closed with more rules: adding up billed quantities across invoices, matching duplicates across vendor records, tolerating small differences in totals, and converting pack quantities. How strong to make the rules baseline before comparing it with an LLM is an open decision for Phase 2, and it should be made using development data only.

## Repository layout

```text
backend/
  app/
    schemas/            Typed records, findings, detection settings
    services/           Money, normalization, CSV import, matching, reconcile
    detectors/rules.py  Pipeline A: deterministic rules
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
2. **AI experiment** — harder generator scenarios (done), a decision on the rules baseline, LLM-only and hybrid detectors, independent scorer, cost logging, held-out evaluation.
3. **Application** — database persistence, review workflow, Overview, Transactions, Findings, and Experiment Lab pages.
4. **Release** — documentation, screenshots, published results.

## Configuration

Copy `.env.example` to `.env` and fill in values. Never commit real secrets or real financial records.

## License

[MIT](LICENSE)
