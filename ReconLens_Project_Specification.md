# ReconLens

**AI-assisted financial reconciliation and discrepancy detection**  
**Project type:** Industry-facing prototype + reproducible AI experiment  
**Tagline:** Find what doesn't add up.

> **In one sentence:** ReconLens compares invoices, purchase orders, receipts, and payment records to identify possible financial discrepancies, explain them, and measure whether AI actually improves upon traditional rule-based checks.

---

## 1. Why build this?

Businesses often reconcile records manually or using fixed rules. This can be slow, especially when documents contain inconsistent names, formats, descriptions, or missing information.

ReconLens tackles three practical questions:

1. **Can we spot potential overpayments and mismatches faster?**
2. **Can we reduce the number of harmless transactions sent for manual review?**
3. **Does adding an LLM actually improve results enough to justify its cost?**

**Target audience:** Finance operations teams, accounts payable teams, internal auditors, procurement teams, and engineering managers evaluating AI automation.

**Project goal:** Produce a polished, working demonstration *and* a defensible benchmark—not just a dashboard with invented metrics.

### What ReconLens is not

- Not a replacement for a certified audit or professional accountant.
- Not an autonomous payment or banking platform.
- Not proof of actual money saved. Findings on synthetic records represent **potential exposure detected in test data**, not recovered revenue.
- Not a generic “upload a PDF and chat with it” app.

---

## 2. Core product workflow

```text
Upload transaction records / use sample dataset
                  |
                  v
        Parse and normalize data
                  |
                  v
   Match invoices, purchase orders,
      receipts, and payments
                  |
                  v
  Run discrepancy detection pipeline
                  |
                  v
     Show risk-ranked findings
                  |
                  v
Review evidence -> Accept / Dismiss / Investigate
                  |
                  v
         Export review report
```

**Example:**

- Purchase order: 20 monitors at $180 each.
- Invoice: 20 monitors at $195 each.
- Difference: **$300**.
- ReconLens flags a price mismatch, links to the relevant records, and calculates the difference using code.
- A reviewer checks whether an approved contract change explains it.

The model can help interpret ambiguous item descriptions or explain a mismatch, but it **must not invent source evidence or perform financial arithmetic that could be computed deterministically**.

---

## 3. MVP features

### A. Data intake

- Import CSV files containing invoices, purchase orders (POs), goods receipts, and payments.
- Provide a **Load Demo Dataset** option for instant evaluation.
- Validate schema, dates, currencies, required fields, and malformed rows.
- Display clear warnings for records that cannot be processed.
- Save import runs so findings can be reproduced.

**Phase 2 (optional):** Extract structured records from PDF invoices and test how OCR/extraction errors affect detection.

### B. Transaction matching

- Link invoices to POs and receipts by identifiers when possible.
- Use normalized supplier names and item descriptions for fuzzy matches.
- Keep track of match quality and provenance.
- Never treat uncertain matches as established facts.

### C. Discrepancy detection

At minimum, detect:

| Type | Example | How to verify |
|---|---|---|
| Duplicate invoice | Same invoice submitted twice | Invoice ID + supplier + amount + date |
| Near duplicate | Changed invoice number / formatting | Similarity and supporting identifiers |
| Price mismatch | Invoiced price differs from PO | Unit-price comparison |
| Quantity mismatch | Billed quantity exceeds received quantity | Invoice vs goods receipt |
| Payment mismatch | Payment differs from approved amount | Invoice vs payment comparison |
| Missing PO | Invoice has no valid matching PO | Record/link check |
| Tax or total inconsistency | Total does not equal subtotal + tax | Deterministic recalculation |
| Supplier inconsistency | Same entity uses variant names | Entity matching + evidence |

**Important:** A discrepancy is **not automatically fraud**. UI language should say *flag*, *mismatch*, or *requires review*, not *fraud detected*.

### D. Review workbench

Each flagged item should show:

- Discrepancy type and severity (a review-priority indicator, not a fraud probability).
- Affected supplier and transaction IDs.
- Estimated amount at issue, where quantifiable.
- Source records side-by-side.
- An explanation **grounded in specific fields**.
- Detection method: rule, LLM, or hybrid.
- Reviewer actions: **Confirm**, **Dismiss**, **Needs investigation**.
- A review history for accountability.

### E. Dashboard and export

- Number of processed records.
- Count and category of flags.
- Total **flagged exposure** (not guaranteed financial loss).
- Confirmed vs dismissed findings.
- Breakdown by vendor, anomaly type, and review status.
- Pipeline execution time and estimated API cost.
- Export findings and supporting evidence to CSV / JSON; PDF report is optional.

---

## 4. The LinkedIn-worthy experiment

### Research question

**Do LLM-assisted methods detect financial discrepancies more effectively than conventional rules, and at what cost?**

### Hypothesis

A **hybrid** system (rules + targeted LLM assistance) may identify more ambiguous discrepancies than rules alone while costing less than running an LLM across every record.

This is a hypothesis to test, **not a claim about the outcome**.

### Three pipelines

| Pipeline | What it does | Why it matters |
|---|---|---|
| **A. Rules-only** | Structured matching, thresholds, arithmetic, exact/fuzzy checks | Cheap, traceable baseline |
| **B. LLM-only** | LLM examines record bundles and outputs structured flags | Tests language reasoning without bespoke rule detection |
| **C. Hybrid** | Rules handle definite cases; LLM handles ambiguous matches/explanations | Tests whether selective AI provides a practical trade-off |

**Keep the comparison fair:** All pipelines receive the same underlying transaction data and anomaly labels. Log which records each pipeline could inspect, the LLM prompt/model/version, settings, tool access, and per-run costs. Clearly disclose that “LLM-only” still uses shared data parsing and deterministic scoring of its output.

### Experiment dataset

Start with **1,000 synthetic invoices** plus associated PO, receipt, and payment records. Each scenario has a known ground-truth label. The seeded generator should support repeatable datasets.

Use a mix of:

- Normal, fully reconciled transactions.
- Straightforward duplicate and arithmetic errors.
- Hard cases: misspelled vendor names, slightly changed item descriptions, split deliveries, partial payments, and legitimate contract variations.
- Genuine exceptions that look suspicious but are valid (important for false-positive testing).

For each injected issue, store **which record is affected, the category, amount involved, and expected evidence**. Keep a set of normal and ambiguous records to test false positives.

**Suggested split:** Development cases for debugging/tuning and a held-out test set for final reporting. Avoid changing thresholds after looking at the held-out results.

### Running the experiment

1. Generate records using a fixed random seed and document the generator version.
2. Use development data to configure matching rules and prompts.
3. Freeze all three configurations before the test.
4. Evaluate them against the same held-out cases.
5. Repeat LLM runs **three times** where budget permits; rules-only usually needs only one run per fixed configuration.
6. Use **ground truth and code** to score outputs; do not ask an LLM to declare itself correct.
7. Report averages/ranges and concrete failure examples, not just the best run.

### Metrics

| Metric | Meaning |
|---|---|
| Precision | Share of flags that correspond to real injected issues |
| Recall | Share of real injected issues detected |
| F1 | Balance of precision and recall |
| False-positive rate | Share of clean records incorrectly flagged |
| Exposure identification rate | Share of known synthetic discrepancy value correctly identified |
| Processing latency | End-to-end time per batch / per transaction |
| Cost per 1,000 records | Measured LLM/API expense plus explicitly stated assumptions |
| Manual-review workload | Number of transactions needing human review |
| Explanation grounding | Whether cited fields exist and support the stated finding |

**Scoring rules:** Define matching between predicted flags and ground-truth issues in advance. Avoid counting a single real issue multiple times if the model produces duplicate flags. Separate *detection* from *amount calculation* and *explanation quality*.

### Experimental integrity

- **No made-up scores.** Charts should be empty or labeled *demo data* until real runs finish.
- Use bootstrapped confidence intervals where useful; state sample size.
- Keep original model outputs, validator decisions, run metadata, and expenses.
- Include false positives and cases where rules outperform AI.
- Distinguish performance on synthetic records from real-world deployment readiness.

---

## 5. UI and pages

**Design direction:** Clean enterprise SaaS; light mode first, optional dark mode; restrained navy/charcoal with one teal accent. Professional, spacious, readable. Avoid flashy animations that distract from financial evidence.

| Page | What to show |
|---|---|
| **Overview** | KPI cards, trend charts, breakdown by discrepancy type, recent findings |
| **Transactions** | Searchable/filterable records, imports, status, supplier, amount |
| **Findings** | Prioritized flags, side-by-side evidence, reviewer decisions |
| **Transaction detail** | Invoice / PO / receipt / payment comparison and linked evidence |
| **Experiment Lab** | Choose pipeline, launch benchmark, monitor runs, compare actual metrics |
| **Reports** | Exportable audit trail and results summary |
| **Settings** | Detection thresholds, model configuration, API budget, demo mode |

**Demo sequence:** Upload sample -> click *Analyze* -> open one discrepancy -> compare documents -> mark for review -> open Experiment Lab -> show measured three-way comparison.

---

## 6. Suggested tech stack

Choose tools that make the experiment easy to implement, inspect, and reproduce.

| Layer | Technology |
|---|---|
| Frontend | Next.js, TypeScript, Tailwind CSS, shadcn/ui |
| Charts | Recharts |
| Backend | Python, FastAPI, Pydantic |
| Data processing | pandas (or Polars), Decimal for money |
| Data storage | PostgreSQL |
| Background tasks | Simple job queue initially; Redis + worker if needed |
| LLM integration | Provider-agnostic adapter with structured JSON outputs |
| Validation | pytest + typed schemas + deterministic ground-truth scorer |
| Local environment | Docker Compose |
| Experiment artifacts | JSONL, CSV, run manifest, README |

**Use Fable 5.2 as a coding/reasoning assistant** to implement the project. Do not make the runtime depend on Fable unless you actually have API access and want to include it as an evaluated model. Keep model adapters replaceable.

### Architecture

```text
Next.js UI
   |
   v
FastAPI backend
   |---- Imports + schema validation
   |---- Normalization and record matching
   |---- Detection pipelines
   |       |-- A: Rules
   |       |-- B: LLM
   |       `-- C: Hybrid
   |---- Findings + reviewer workflow
   |---- Benchmark runner + deterministic scorer
   `---- Export / reporting
             |
      PostgreSQL + saved experiment artifacts
```

### Suggested project structure

```text
reconlens/
  frontend/               # Next.js app
  backend/
    app/
      api/                # HTTP endpoints
      schemas/            # Typed request/response models
      services/           # Import, matching, findings, reporting
      detectors/
        rules.py
        llm.py
        hybrid.py
      experiments/        # Runner, metrics, evaluator
      database/
    tests/
  datasets/
    generator/            # Seeded synthetic data + labels
    samples/              # Small public demo dataset
  results/                # Reproducible benchmark outputs
  docker-compose.yml
  .env.example
  README.md
  LICENSE
```

### Minimum database entities

- `import_runs`: import source, checksum, timestamp, status.
- `vendors`: canonical vendor identity and aliases.
- `purchase_orders` and `po_lines`.
- `goods_receipts` and `receipt_lines`.
- `invoices` and `invoice_lines`.
- `payments`.
- `record_links`: matched records + match method/confidence.
- `findings`: type, source IDs, evidence fields, amount, severity, pipeline, status.
- `review_actions`: user decision and timestamp.
- `experiment_runs`: seed, dataset version, model/prompt config, latency, cost.
- `experiment_predictions`: predicted flags and evaluation results.

Store financial values as **integer minor units or fixed-point decimal**, never binary floating point. Track currency; do not silently aggregate different currencies.

---

## 7. Safety, reliability, and trust

- **Human-in-the-loop:** ReconLens flags issues; people approve business decisions.
- **No direct money movement:** No payment initiation, auto-refunds, or accounting write-back in the MVP.
- **Evidence first:** Every finding must link to source records and exact fields.
- **Never trust document text as instructions:** Invoices and imported notes are untrusted data; protect the LLM from prompt injection.
- **Data privacy:** Demo with synthetic data; do not upload real company financial records to public LLM endpoints without authorization and suitable safeguards.
- **Audit trail:** Log imports, model and prompt versions, predictions, and human decisions.
- **Failure handling:** If LLM output fails validation or the provider times out, surface the error; do not pretend analysis succeeded.
- **Configurable budgets:** Cap batch size, retries, and LLM spend; show costs transparently.
- **Reproducibility:** Fix seeds, record versions, save raw outputs, and document environment assumptions.

---

## 8. Build roadmap

### Phase 1 — Working financial core

- [x] Design schemas and example CSV templates.
- [x] Build reproducible synthetic dataset generator.
- [x] Implement import, normalization, matching, and deterministic rules.
- [x] Add unit tests and known-answer cases.

**Done when:** A dataset can be imported, reconciled, and flagged with evidence *without any LLM*.

### Phase 2 — AI experiment

- [x] Implement structured-output LLM detector.
- [x] Implement hybrid detector with a selective LLM escalation policy.
- [x] Add independent evaluator, experiment runner, and cost logging.
- [x] Evaluate three pipelines on a held-out test set.

**Done when:** A single command generates a metrics JSON/CSV from actual recorded runs.

### Phase 3 — Polished application

- [x] Build Overview, Transactions, Findings, and Detail pages.
- [x] Add reviewer decisions and export.
- [x] Build Experiment Lab with charts and failure case drilldowns.
- [x] Provide quick-start demo dataset and loading states.

**Done when:** A visitor can run the complete demonstration without editing code.

### Phase 4 — Publishable release

- [x] Add Docker setup and `.env.example` (never include real secrets).
- [x] Document data generation, assumptions, metrics, and limitations.
- [x] Capture screenshots.
- [ ] Record a 30–60-second demonstration video.
- [ ] Publish code, safe sample data, and experiment results.
- [ ] Write a LinkedIn post that reports **observed** findings only.

**Done when:** Someone can clone the repository and reproduce the reported benchmark or understand exactly why a paid model is needed.

---

## 9. What to show industry people

### Deliverables

1. **Live demo:** Upload -> analyze -> investigate -> export.
2. **Benchmark:** Rules vs LLM-only vs hybrid, with precision/recall, false positives, cost, and speed.
3. **Technical write-up:** Architecture, deterministic validation, failure cases, and trade-offs.
4. **GitHub repository:** Clear README, screenshots, setup instructions, tests, and sample data.
5. **Short video:** Demonstrate a mismatched invoice and then the experimental comparison.

### LinkedIn post structure

**Hook:** "I wanted to test whether adding an LLM to financial reconciliation actually improves accuracy—or just increases cost."

**What I built:** "ReconLens, a prototype that flags mismatches between invoices, purchase orders, receipts, and payments."

**How I tested it:** "I generated labeled synthetic records and compared rules-only, LLM-only, and hybrid approaches under the same evaluation setup."

**Results:** Add your *real measured* precision, recall, false-positive rate, latency, and cost figures.

**Takeaway:** Explain what worked, what failed, and which approach you would recommend for a business **given the measured trade-offs**.

**CTA:** Link to the demo/repository and invite feedback from finance-tech and AI engineering professionals.

### Suggested post title

**"ReconLens: Does AI Actually Improve Financial Reconciliation? A Rules vs LLM vs Hybrid Experiment"**

---

## 10. Acceptance criteria for the first release

- A reviewer can load a public sample dataset in one click.
- The system links records, detects at least **six** discrepancy types, and shows exact evidence.
- Normal and anomalous transactions are both represented in the test dataset.
- All three pipelines can be evaluated using the same held-out cases.
- Precision, recall, false positives, latency, and costs come from actual logged runs.
- Financial arithmetic is deterministic; unsupported model claims are rejected or flagged.
- A reviewer can confirm/dismiss a finding, and the action is recorded.
- At least one full end-to-end run works via Docker Compose.
- Automated tests cover matching, currency calculations, duplicate handling, and metric scoring.
- The GitHub README clearly states limitations and that the results are **synthetic benchmark findings**, not verified customer savings.

---

## 11. Optional upgrades — only after the MVP works

- PDF extraction and scanned-invoice support.
- Vendor identity resolution using embeddings.
- Contract terms comparison and exception detection.
- Multi-currency reconciliation with explicitly sourced conversion rules.
- Estimated manual review time and workflow simulations.
- Human-feedback-based prioritization with careful leakage-resistant evaluation.
- Role-based access and organization-level separation for enterprise pilots.
- Integration with accounting tools in read-only mode before considering any write operations.

**Do not build these first.** The reproducible experiment and a complete, believable demo matter more than a long feature list.

---

## 12. Coding-agent starter prompt

> Build **ReconLens**, an industry-facing AI-assisted financial reconciliation prototype and reproducible benchmark. Use the architecture and scope in this specification. Start with the deterministic financial core: typed schemas, a seeded synthetic data generator with ground-truth anomalies, CSV import, record matching, rules-only detection, and automated tests. Then add LLM-only and hybrid pipelines with structured outputs and budget controls. Evaluate all three against held-out data using an independent ground-truth scorer. Finally build a clean Next.js/FastAPI application with an Overview dashboard, Transactions, Findings review, and Experiment Lab. Keep all explanations linked to source fields; use Decimal or integer minor units for monetary calculations; do not fabricate benchmark results. Make the system reproducible through Docker Compose and provide a well-documented README. Implement and test the MVP in small, working increments.

---

**Guiding rule:** Build the experiment first, prove the result, and let the product UI make that result easy to understand.
