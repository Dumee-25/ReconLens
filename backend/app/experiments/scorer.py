"""Deterministic scorer: predictions against ground-truth labels.

This module is the only judge of a pipeline's output. It never asks a model
whether a prediction is right, and it does not import any detector.

Matching rule (fixed before any LLM pipeline was written)
---------------------------------------------------------
* The unit scored is the pair (invoice_id, discrepancy type).
* Each invoice has at most one true pair, taken from ``labels.csv``.
* Predictions are reduced to their distinct pairs first, so several flags of
  one type on one invoice count once and cannot inflate any metric.
* True positive: a predicted pair that equals a true pair.
* False positive: any other predicted pair. That includes a flag of the wrong
  type on an invoice that does have an anomaly, and any flag on an invoice id
  that is not in the dataset.
* False negative: a true pair that was not predicted.

Detection, amounts and explanations are scored separately:

* Detection: precision, recall, F1 from the counts above; the false-positive
  rate is the share of invoices with no anomaly that received any flag.
* Exposure identified: the labelled value of the true positives as a share of
  all labelled value, per currency. It measures detection, not arithmetic.
* Amount accuracy: among true positives whose label carries an amount, the
  share where the predicted amount equals it exactly (one matching finding, or
  the sum of the matching findings).
* Grounding: the share of findings whose every citation resolves to a real
  record and field holding the cited value (see ``grounding.py``).
* Evidence coverage: for true positives, how many of the label's expected
  evidence fields were cited.
"""

from __future__ import annotations

import random
from collections import Counter, defaultdict
from dataclasses import dataclass

from pydantic import BaseModel

from app.experiments.grounding import EvidenceIndex
from app.experiments.labels import Label
from app.schemas.findings import Finding, FindingType
from app.schemas.records import Dataset

SCORER_VERSION = "1.0.0"


class Metric(BaseModel):
    value: float | None
    ci95_low: float | None = None
    ci95_high: float | None = None


class CategoryScore(BaseModel):
    true_positives: int
    false_positives: int
    false_negatives: int
    precision: float | None
    recall: float | None
    f1: float | None


class ScenarioScore(BaseModel):
    invoices: int
    has_anomaly: bool
    # Anomaly scenarios: invoices flagged under the right type.
    # Valid scenarios: invoices that received any flag.
    caught: int | None = None
    wrongly_flagged: int | None = None


class ExposureScore(BaseModel):
    labelled_minor: int
    identified_minor: int
    rate: float | None


class InvoiceOutcome(BaseModel):
    invoice_id: str
    scenario: str
    expected: str
    predicted: list[str]
    outcome: str  # true_positive | false_negative | true_negative | false_positive
    extra_types: list[str]
    amount_expected_minor: int | None
    amount_predicted_minor: int | None
    amount_exact: bool | None


class ScoreReport(BaseModel):
    scorer_version: str = SCORER_VERSION
    invoices: int
    anomalous_invoices: int
    valid_invoices: int
    predictions: int
    predicted_pairs: int
    repeated_flags_collapsed: int
    predictions_on_unknown_invoices: int

    true_positives: int
    false_positives: int
    false_negatives: int
    precision: Metric
    recall: Metric
    f1: Metric
    false_positive_rate: Metric

    # Lenient view: was the invoice flagged at all, whatever the type?
    invoice_level_recall: float | None
    invoice_level_precision: float | None

    manual_review_invoices: int
    manual_review_share: float | None

    exposure: dict[str, ExposureScore]
    amounts_scored: int
    amounts_exact: int
    amount_accuracy: float | None

    grounding_checked: bool
    grounded_findings: int | None
    grounding_rate: float | None
    grounding_problems: list[str]
    evidence_coverage: float | None

    by_category: dict[str, CategoryScore]
    by_scenario: dict[str, ScenarioScore]
    bootstrap_resamples: int
    bootstrap_seed: int


@dataclass
class ScoreResult:
    report: ScoreReport
    outcomes: list[InvoiceOutcome]


def _ratio(numerator: float, denominator: float) -> float | None:
    return numerator / denominator if denominator else None


def _f1(precision: float | None, recall: float | None) -> float | None:
    if precision is None or recall is None or precision + recall == 0:
        return None
    return 2 * precision * recall / (precision + recall)


def _detection(tp: int, fp: int, fn: int) -> tuple[float | None, float | None, float | None]:
    precision, recall = _ratio(tp, tp + fp), _ratio(tp, tp + fn)
    return precision, recall, _f1(precision, recall)


def _interval(samples: list[float | None]) -> tuple[float | None, float | None]:
    values = sorted(v for v in samples if v is not None)
    if not values:
        return None, None
    low = values[int(0.025 * (len(values) - 1))]
    high = values[int(round(0.975 * (len(values) - 1)))]
    return low, high


def score(
    labels: dict[str, Label],
    predictions: list[Finding],
    dataset: Dataset | None = None,
    *,
    bootstrap_resamples: int = 1000,
    bootstrap_seed: int = 0,
) -> ScoreResult:
    """Score predictions against labels. ``dataset`` enables grounding checks."""
    by_pair: dict[tuple[str, FindingType], list[Finding]] = defaultdict(list)
    for finding in predictions:
        by_pair[(finding.invoice_id, finding.type)].append(finding)
    types_by_invoice: dict[str, set[FindingType]] = defaultdict(set)
    for invoice_id, kind in by_pair:
        types_by_invoice[invoice_id].add(kind)

    unknown_pairs = [pair for pair in by_pair if pair[0] not in labels]
    unknown_predictions = sum(len(by_pair[pair]) for pair in unknown_pairs)

    category_counts: dict[str, Counter[str]] = {k.value: Counter() for k in FindingType}
    for _, kind in unknown_pairs:
        category_counts[kind.value]["fp"] += 1

    outcomes: list[InvoiceOutcome] = []
    # Per invoice: (tp, fp, fn, is valid, valid and flagged) for the bootstrap.
    per_invoice: list[tuple[int, int, int, int, int]] = []
    exposure_labelled: Counter[str] = Counter()
    exposure_identified: Counter[str] = Counter()
    amounts_scored = amounts_exact = 0
    coverage: list[float] = []
    scenarios: dict[str, list[bool]] = defaultdict(list)

    for invoice_id in sorted(labels):
        label = labels[invoice_id]
        predicted = types_by_invoice.get(invoice_id, set())
        amount_predicted: int | None = None
        amount_exact: bool | None = None

        if label.is_anomaly:
            assert label.category is not None
            hit = label.category in predicted
            extra = sorted(kind.value for kind in predicted - {label.category})
            outcome = "true_positive" if hit else "false_negative"
            category_counts[label.category.value]["tp" if hit else "fn"] += 1
            for kind in extra:
                category_counts[kind]["fp"] += 1
            per_invoice.append((int(hit), len(extra), int(not hit), 0, 0))
            scenarios[label.scenario].append(hit)

            if label.amount_minor is not None:
                exposure_labelled[label.currency] += label.amount_minor
                if hit:
                    exposure_identified[label.currency] += label.amount_minor
            if hit:
                matching = by_pair[(invoice_id, label.category)]
                if label.amount_minor is not None:
                    amounts = [
                        f.amount_minor
                        for f in matching
                        if f.amount_minor is not None and f.currency == label.currency
                    ]
                    amount_predicted = sum(amounts) if amounts else None
                    amount_exact = label.amount_minor in amounts or (
                        bool(amounts) and sum(amounts) == label.amount_minor
                    )
                    amounts_scored += 1
                    amounts_exact += int(amount_exact)
                if label.expected_evidence:
                    cited = {f"{e.record_type}.{e.field}" for f in matching for e in f.evidence}
                    wanted = set(label.expected_evidence)
                    coverage.append(len(wanted & cited) / len(wanted))
        else:
            extra = sorted(kind.value for kind in predicted)
            outcome = "false_positive" if extra else "true_negative"
            for kind in extra:
                category_counts[kind]["fp"] += 1
            per_invoice.append((0, len(extra), 0, 1, int(bool(extra))))
            scenarios[label.scenario].append(bool(extra))

        outcomes.append(
            InvoiceOutcome(
                invoice_id=invoice_id,
                scenario=label.scenario,
                expected=label.category.value if label.category else "none",
                predicted=sorted(kind.value for kind in predicted),
                outcome=outcome,
                extra_types=extra,
                amount_expected_minor=label.amount_minor,
                amount_predicted_minor=amount_predicted,
                amount_exact=amount_exact,
            )
        )

    unknown_fp = len(unknown_pairs)
    tp = sum(row[0] for row in per_invoice)
    fp = sum(row[1] for row in per_invoice) + unknown_fp
    fn = sum(row[2] for row in per_invoice)
    valid = sum(row[3] for row in per_invoice)
    valid_flagged = sum(row[4] for row in per_invoice)
    precision, recall, f1 = _detection(tp, fp, fn)
    false_positive_rate = _ratio(valid_flagged, valid)

    # Percentile bootstrap over invoices.
    rng = random.Random(bootstrap_seed)
    samples: dict[str, list[float | None]] = {"p": [], "r": [], "f": [], "fpr": []}
    count = len(per_invoice)
    for _ in range(bootstrap_resamples if count else 0):
        b_tp = b_fp = b_fn = b_valid = b_flagged = 0
        for _ in range(count):
            row = per_invoice[rng.randrange(count)]
            b_tp += row[0]
            b_fp += row[1]
            b_fn += row[2]
            b_valid += row[3]
            b_flagged += row[4]
        b_precision, b_recall, b_f1 = _detection(b_tp, b_fp + unknown_fp, b_fn)
        samples["p"].append(b_precision)
        samples["r"].append(b_recall)
        samples["f"].append(b_f1)
        samples["fpr"].append(_ratio(b_flagged, b_valid))

    def metric(value: float | None, key: str) -> Metric:
        low, high = _interval(samples[key])
        return Metric(value=value, ci95_low=low, ci95_high=high)

    flagged_known = {i for i in types_by_invoice if i in labels}
    flagged_anomalous = sum(1 for i in flagged_known if labels[i].is_anomaly)
    anomalous = len(labels) - valid
    review_invoices = len(types_by_invoice)

    grounded: int | None = None
    problems: list[str] = []
    if dataset is not None:
        index = EvidenceIndex(dataset)
        grounded = 0
        for finding in predictions:
            if not finding.evidence:
                issue: str | None = "cites no evidence"
            else:
                issue = next(filter(None, map(index.problem, finding.evidence)), None)
            if issue is None:
                grounded += 1
            else:
                problems.append(f"{finding.finding_id} ({finding.invoice_id}): {issue}")

    by_category = {}
    for kind, counts in category_counts.items():
        c_precision, c_recall, c_f1 = _detection(counts["tp"], counts["fp"], counts["fn"])
        by_category[kind] = CategoryScore(
            true_positives=counts["tp"], false_positives=counts["fp"],
            false_negatives=counts["fn"], precision=c_precision, recall=c_recall, f1=c_f1,
        )
    by_scenario = {}
    for scenario in sorted(scenarios):
        flags = scenarios[scenario]
        has_anomaly = next(lb.is_anomaly for lb in labels.values() if lb.scenario == scenario)
        by_scenario[scenario] = ScenarioScore(
            invoices=len(flags),
            has_anomaly=has_anomaly,
            caught=sum(flags) if has_anomaly else None,
            wrongly_flagged=None if has_anomaly else sum(flags),
        )

    report = ScoreReport(
        invoices=len(labels),
        anomalous_invoices=anomalous,
        valid_invoices=valid,
        predictions=len(predictions),
        predicted_pairs=len(by_pair),
        repeated_flags_collapsed=len(predictions) - len(by_pair),
        predictions_on_unknown_invoices=unknown_predictions,
        true_positives=tp,
        false_positives=fp,
        false_negatives=fn,
        precision=metric(precision, "p"),
        recall=metric(recall, "r"),
        f1=metric(f1, "f"),
        false_positive_rate=metric(false_positive_rate, "fpr"),
        invoice_level_recall=_ratio(flagged_anomalous, anomalous),
        invoice_level_precision=_ratio(flagged_anomalous, review_invoices),
        manual_review_invoices=review_invoices,
        manual_review_share=_ratio(review_invoices, len(labels)),
        exposure={
            currency: ExposureScore(
                labelled_minor=total,
                identified_minor=exposure_identified[currency],
                rate=_ratio(exposure_identified[currency], total),
            )
            for currency, total in sorted(exposure_labelled.items())
        },
        amounts_scored=amounts_scored,
        amounts_exact=amounts_exact,
        amount_accuracy=_ratio(amounts_exact, amounts_scored),
        grounding_checked=dataset is not None,
        grounded_findings=grounded,
        grounding_rate=_ratio(grounded, len(predictions)) if grounded is not None else None,
        grounding_problems=problems[:50],
        evidence_coverage=_ratio(sum(coverage), len(coverage)),
        by_category=by_category,
        by_scenario=by_scenario,
        bootstrap_resamples=bootstrap_resamples,
        bootstrap_seed=bootstrap_seed,
    )
    return ScoreResult(report=report, outcomes=outcomes)
