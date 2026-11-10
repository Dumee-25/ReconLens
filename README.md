# ReconLens

**Find what doesn't add up.**

ReconLens compares invoices, purchase orders, goods receipts, and payment records to flag possible financial discrepancies, explain them with evidence from the source fields, and measure whether an LLM actually improves on traditional rule-based checks.

It is two things at once: a working reconciliation prototype, and a reproducible experiment comparing three detection pipelines (rules-only, LLM-only, and hybrid) on labeled synthetic data.

> **Status:** early scaffold. No pipeline has been implemented or benchmarked yet, so there are no results to report. See the [project specification](ReconLens_Project_Specification.md) for the full scope and roadmap.

## Limitations

- Not a replacement for a certified audit or a professional accountant.
- It flags items for human review. A flag is a mismatch, not evidence of fraud.
- No payment initiation or accounting write-back.
- All benchmark data is synthetic. Any figures published here will be synthetic benchmark findings, not verified customer savings.

## Planned stack

| Layer | Technology |
|---|---|
| Frontend | Next.js, TypeScript, Tailwind CSS, shadcn/ui, Recharts |
| Backend | Python, FastAPI, Pydantic |
| Data | pandas, `Decimal` for money, PostgreSQL |
| LLM | Provider-agnostic adapter with structured JSON output |
| Testing | pytest, typed schemas, deterministic ground-truth scorer |
| Local environment | Docker Compose |

## Repository layout

```text
frontend/               Next.js app
backend/
  app/
    api/                HTTP endpoints
    schemas/            Typed request/response models
    services/           Import, matching, findings, reporting
    detectors/          Rules, LLM, and hybrid pipelines
    experiments/        Runner, metrics, evaluator
    database/
  tests/
datasets/
  generator/            Seeded synthetic data + ground-truth labels
  samples/              Small public demo dataset
results/                Reproducible benchmark outputs
```

## Roadmap

1. **Financial core** — schemas, seeded synthetic data generator, CSV import, matching, deterministic rules, tests.
2. **AI experiment** — LLM-only and hybrid detectors, independent evaluator, cost logging, held-out evaluation.
3. **Application** — Overview, Transactions, Findings, Detail, and Experiment Lab pages.
4. **Release** — Docker Compose setup, documentation, published results.

## Configuration

Copy `.env.example` to `.env` and fill in values. Never commit real secrets or real financial records.
