"""The scorer: known predictions against known labels."""

import csv
import inspect
import json

import pytest

from app import cli
from app.experiments import grounding, scorer
from app.experiments import labels as labels_module
from app.experiments.grounding import EvidenceIndex
from app.experiments.labels import Label, LabelError, is_held_out, load_labels
from app.experiments.runner import (
    HeldOutError,
    load_predictions,
    run_experiment,
    save_run,
)
from app.experiments.scorer import score
from app.schemas.findings import EvidenceField, Finding, FindingType
from tests.conftest import DEMO_DATASET

PRICE = FindingType.PRICE_MISMATCH
QUANTITY = FindingType.QUANTITY_MISMATCH
DUPLICATE = FindingType.DUPLICATE_INVOICE


def label(invoice_id, category=None, amount=None, *, scenario=None, evidence=()) -> Label:
    return Label(
        invoice_id=invoice_id,
        scenario=scenario or (category.value if category else "clean"),
        is_anomaly=category is not None,
        category=category,
        amount_minor=amount,
        currency="USD",
        related_record_ids=[],
        expected_evidence=list(evidence),
    )


def flag(invoice_id, kind, amount=None, *, evidence=(), n=0) -> Finding:
    return Finding(
        finding_id=f"F-{invoice_id}-{kind.value}-{n}",
        type=kind,
        severity="low",
        invoice_id=invoice_id,
        vendor_id="V1",
        amount_minor=amount,
        currency="USD",
        evidence=list(evidence),
        explanation="test",
    )


def labelled(*items: Label) -> dict[str, Label]:
    return {item.invoice_id: item for item in items}


def report_for(labels, predictions, **kwargs):
    return score(labels, predictions, bootstrap_resamples=0, **kwargs).report


# -- detection --------------------------------------------------------------


def test_perfect_predictions():
    labels = labelled(label("A", PRICE, 30000), label("B"))
    report = report_for(labels, [flag("A", PRICE, 30000)])
    assert (report.true_positives, report.false_positives, report.false_negatives) == (1, 0, 0)
    assert report.precision.value == report.recall.value == report.f1.value == 1.0
    assert report.false_positive_rate.value == 0.0
    assert report.exposure["USD"].rate == 1.0
    assert report.amount_accuracy == 1.0
    assert report.manual_review_invoices == 1
    assert report.manual_review_share == 0.5


def test_repeated_flags_on_one_issue_count_once():
    labels = labelled(label("A", PRICE, 30000), label("B"))
    predictions = [flag("A", PRICE, 30000, n=i) for i in range(5)]
    report = report_for(labels, predictions)
    assert report.predictions == 5
    assert report.predicted_pairs == 1
    assert report.repeated_flags_collapsed == 4
    assert (report.true_positives, report.false_positives) == (1, 0)
    assert report.precision.value == 1.0


def test_wrong_type_on_an_anomalous_invoice_is_a_miss_and_a_false_positive():
    labels = labelled(label("A", PRICE, 30000), label("B"))
    result = score(labels, [flag("A", QUANTITY, 500)], bootstrap_resamples=0)
    report = result.report
    assert (report.true_positives, report.false_positives, report.false_negatives) == (0, 1, 1)
    assert report.precision.value == 0.0
    assert report.recall.value == 0.0
    assert report.f1.value is None
    # The lenient view still credits having looked at the right invoice.
    assert report.invoice_level_recall == 1.0
    assert report.false_positive_rate.value == 0.0
    outcome = next(o for o in result.outcomes if o.invoice_id == "A")
    assert outcome.outcome == "false_negative"
    assert outcome.extra_types == ["quantity_mismatch"]


def test_right_type_plus_an_extra_type():
    labels = labelled(label("A", PRICE, 30000))
    report = report_for(labels, [flag("A", PRICE, 30000), flag("A", QUANTITY, 1)])
    assert (report.true_positives, report.false_positives, report.false_negatives) == (1, 1, 0)
    assert report.precision.value == 0.5
    assert report.recall.value == 1.0


def test_flag_on_a_valid_invoice():
    labels = labelled(label("A", PRICE, 30000), label("B"), label("C"), label("D"))
    report = report_for(labels, [flag("A", PRICE, 30000), flag("B", QUANTITY, 5)])
    assert report.false_positives == 1
    assert report.false_positive_rate.value == pytest.approx(1 / 3)
    assert report.precision.value == 0.5
    assert report.invoice_level_precision == 0.5


def test_no_predictions():
    labels = labelled(label("A", PRICE, 30000), label("B"))
    report = report_for(labels, [])
    assert report.precision.value is None
    assert report.recall.value == 0.0
    assert report.f1.value is None
    assert report.false_positive_rate.value == 0.0
    assert report.grounding_rate is None
    assert report.manual_review_invoices == 0


def test_prediction_on_an_invoice_that_does_not_exist():
    labels = labelled(label("A", PRICE, 30000))
    report = report_for(labels, [flag("A", PRICE, 30000), flag("GHOST", DUPLICATE, 1)])
    assert report.predictions_on_unknown_invoices == 1
    assert report.false_positives == 1
    assert report.precision.value == 0.5
    assert report.by_category["duplicate_invoice"].false_positives == 1
    assert report.manual_review_invoices == 2


def test_breakdowns_by_category_and_scenario():
    labels = labelled(
        label("A", PRICE, 100, scenario="price_mismatch"),
        label("B", PRICE, 100, scenario="price_mismatch_abbreviated"),
        label("C", scenario="split_delivery"),
        label("D", scenario="split_delivery"),
    )
    report = report_for(labels, [flag("A", PRICE, 100), flag("C", QUANTITY, 5)])
    price = report.by_category["price_mismatch"]
    assert (price.true_positives, price.false_negatives, price.false_positives) == (1, 1, 0)
    assert price.recall == 0.5
    assert report.by_category["quantity_mismatch"].false_positives == 1
    assert report.by_scenario["price_mismatch"].caught == 1
    assert report.by_scenario["price_mismatch_abbreviated"].caught == 0
    split = report.by_scenario["split_delivery"]
    assert (split.invoices, split.wrongly_flagged, split.caught) == (2, 1, None)


# -- exposure and amounts ---------------------------------------------------


def test_exposure_counts_the_labelled_value_of_what_was_caught():
    labels = labelled(label("A", PRICE, 30000), label("B", QUANTITY, 70000))
    # The predicted amount is wrong on purpose: exposure measures detection.
    report = report_for(labels, [flag("A", PRICE, 999)])
    exposure = report.exposure["USD"]
    assert (exposure.labelled_minor, exposure.identified_minor) == (100000, 30000)
    assert exposure.rate == 0.3
    assert report.amount_accuracy == 0.0


def test_amount_accuracy_is_scored_apart_from_detection():
    labels = labelled(
        label("A", PRICE, 30000),
        label("B", PRICE, 30000),
        label("C", PRICE, 30000),
        label("D", FindingType.SUPPLIER_INCONSISTENCY),
    )
    predictions = [
        flag("A", PRICE, 30000),
        flag("B", PRICE, 25000),
        flag("C", PRICE, 10000, n=1),
        flag("C", PRICE, 20000, n=2),  # two lines adding up to the labelled amount
        flag("D", FindingType.SUPPLIER_INCONSISTENCY),
    ]
    result = score(labels, predictions, bootstrap_resamples=0)
    assert result.report.recall.value == 1.0
    assert (result.report.amounts_scored, result.report.amounts_exact) == (3, 2)
    by_id = {o.invoice_id: o for o in result.outcomes}
    assert by_id["B"].amount_exact is False
    assert by_id["C"].amount_predicted_minor == 30000
    assert by_id["D"].amount_exact is None  # the label carries no amount


# -- grounding --------------------------------------------------------------


@pytest.fixture
def monitors(builder):
    lines = [("MON-24", "Dell 24in Monitor", 20, 18000)]
    builder.po("PO-1", lines).receipt("GR-1", "PO-1", {1: 20})
    builder.invoice("I-1", [("MON-24", "Dell 24in Monitor", 20, 19500)], po_id="PO-1")
    builder.payment("PAY-1", "I-1", 390000)
    return builder.data


def cite(record_type, record_id, field, value) -> EvidenceField:
    return EvidenceField(record_type=record_type, record_id=record_id, field=field, value=value)


@pytest.mark.parametrize(
    "evidence",
    [
        cite("invoice_line", "I-1#1", "unit_price", "USD 195.00"),
        cite("invoice_line", "I-1#1", "unit_price", "195.00"),
        cite("invoice_line", "I-1#1", "unit_price", "195"),
        cite("invoice_line", "I-1#1", "quantity", "20"),
        cite("invoice_line", "I-1#1", "quantity", "20.0"),
        cite("po_line", "PO-1#1", "unit_price", "USD 180.00"),
        cite("invoice", "I-1", "total", "USD 3,900.00"),
        cite("invoice", "I-1", "invoice_date", "2026-01-15"),
        cite("invoice", "I-1", "po_id", "PO-1"),
        cite("invoice", "I-1", "notes", "(blank)"),
        cite("receipt_line", "GR-1#1", "quantity_received", "20"),
        cite("payment", "PAY-1", "amount", "USD 3,900.00"),
        cite("vendor", "V1", "name", "Acme Supply Ltd"),
    ],
)
def test_real_citations_are_grounded(monitors, evidence):
    assert EvidenceIndex(monitors).problem(evidence) is None


@pytest.mark.parametrize(
    ("evidence", "reason"),
    [
        (cite("invoice_line", "I-1#1", "unit_price", "USD 180.00"), "not 'USD 180.00'"),
        (cite("invoice_line", "I-1#9", "unit_price", "USD 195.00"), "does not exist"),
        (cite("invoice", "I-404", "total", "USD 1.00"), "does not exist"),
        (cite("invoice", "I-1", "approval_status", "approved"), "has no field"),
        (cite("contract", "C-1", "price", "1"), "unknown record type"),
        (cite("invoice_line", "I-1", "quantity", "20"), "does not exist"),
        (cite("invoice", "I-1", "po_id", "(blank)"), "not '(blank)'"),
        (cite("invoice", "I-1", "total", "about four thousand"), "not 'about four thousand'"),
    ],
)
def test_invented_citations_are_not_grounded(monitors, evidence, reason):
    assert reason in EvidenceIndex(monitors).problem(evidence)


def test_grounding_rate_and_evidence_coverage(monitors):
    labels = labelled(
        label("I-1", PRICE, 30000, evidence=["invoice_line.unit_price", "po_line.unit_price"])
    )
    real = cite("invoice_line", "I-1#1", "unit_price", "USD 195.00")
    invented = cite("po_line", "PO-1#1", "unit_price", "USD 100.00")
    predictions = [
        flag("I-1", PRICE, 30000, evidence=[real], n=1),
        flag("I-1", PRICE, 30000, evidence=[real, invented], n=2),
        flag("I-1", QUANTITY, 1, n=3),  # cites nothing
    ]
    report = report_for(labels, predictions, dataset=monitors)
    assert report.grounding_checked
    assert (report.grounded_findings, report.predictions) == (1, 3)
    assert report.grounding_rate == pytest.approx(1 / 3)
    assert len(report.grounding_problems) == 2
    assert any("cites no evidence" in problem for problem in report.grounding_problems)
    # Both expected fields were cited by the matching findings, real or not:
    # coverage asks what was pointed at, grounding asks whether it was true.
    assert report.evidence_coverage == 1.0

    only_one = report_for(labels, predictions[:1], dataset=monitors)
    assert only_one.evidence_coverage == 0.5
    assert only_one.grounding_rate == 1.0


def test_grounding_is_skipped_without_a_dataset():
    report = report_for(labelled(label("A", PRICE, 1)), [flag("A", PRICE, 1)])
    assert not report.grounding_checked
    assert report.grounding_rate is None


# -- bootstrap --------------------------------------------------------------


def _mixed():
    labels, predictions = {}, []
    for n in range(40):
        invoice_id = f"A{n}"
        labels[invoice_id] = label(invoice_id, PRICE, 100)
        if n % 4:
            predictions.append(flag(invoice_id, PRICE, 100))
    for n in range(60):
        invoice_id = f"V{n}"
        labels[invoice_id] = label(invoice_id)
        if n % 10 == 0:
            predictions.append(flag(invoice_id, QUANTITY, 5))
    return labels, predictions


def test_bootstrap_intervals_bracket_the_estimate_and_are_reproducible():
    labels, predictions = _mixed()
    first = score(labels, predictions, bootstrap_resamples=300, bootstrap_seed=7).report
    again = score(labels, predictions, bootstrap_resamples=300, bootstrap_seed=7).report
    other = score(labels, predictions, bootstrap_resamples=300, bootstrap_seed=8).report
    assert first == again
    assert first.recall.value == 0.75
    for metric in (first.precision, first.recall, first.f1, first.false_positive_rate):
        assert metric.ci95_low <= metric.value <= metric.ci95_high
        assert metric.ci95_low < metric.ci95_high
    assert (first.recall.ci95_low, first.recall.ci95_high) != (
        other.recall.ci95_low, other.recall.ci95_high,
    )
    assert first.recall.value == other.recall.value


# -- independence, labels, held-out split -----------------------------------


@pytest.mark.parametrize("module", [scorer, grounding, labels_module])
def test_scoring_code_does_not_import_any_detector(module):
    assert "detectors" not in inspect.getsource(module)


def test_demo_labels_load():
    labels = load_labels(DEMO_DATASET)
    assert len(labels) == 120
    assert any(lb.is_anomaly for lb in labels.values())
    assert all((lb.category is None) != lb.is_anomaly for lb in labels.values())


def _write_labels(directory, rows):
    header = (
        "invoice_id,scenario,is_anomaly,category,amount,currency,"
        "related_record_ids,expected_evidence"
    )
    (directory / "labels.csv").write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")


@pytest.mark.parametrize(
    "row",
    [
        "I-1,clean,false,price_mismatch,,USD,,",  # category on a valid invoice
        "I-1,x,true,none,,USD,,",  # anomaly without a category
        "I-1,x,true,made_up_type,,USD,,",
        "I-1,x,maybe,none,,USD,,",
        "I-1,x,true,price_mismatch,3.999,USD,,",
    ],
)
def test_inconsistent_labels_are_rejected(tmp_path, row):
    _write_labels(tmp_path, [row])
    with pytest.raises(LabelError):
        load_labels(tmp_path)


def test_duplicate_and_missing_labels_are_rejected(tmp_path):
    with pytest.raises(LabelError):
        load_labels(tmp_path)
    _write_labels(tmp_path, ["I-1,clean,false,none,,USD,,", "I-1,clean,false,none,,USD,,"])
    with pytest.raises(LabelError):
        load_labels(tmp_path)


@pytest.fixture(scope="module")
def generated(generator_module, tmp_path_factory):
    out = tmp_path_factory.mktemp("scored")
    generator_module.generate(out, seed=321, n_invoices=300)
    return out


def test_held_out_split_needs_an_explicit_decision(generated):
    assert is_held_out(generated / "test")
    assert not is_held_out(generated / "dev")
    assert not is_held_out(DEMO_DATASET)
    with pytest.raises(HeldOutError):
        run_experiment(generated / "test", bootstrap_resamples=0)
    run = run_experiment(generated / "test", final=True, bootstrap_resamples=0)
    assert run.metadata["dataset"]["held_out_split"] is True
    assert cli.main(["evaluate", str(generated / "test")]) == 2


# -- runner -----------------------------------------------------------------


def test_rules_run_on_dev_is_fully_grounded_and_saved(generated, tmp_path):
    run = run_experiment(generated / "dev", bootstrap_resamples=50)
    report = run.result.report
    assert report.invoices == len(run.result.outcomes)
    assert report.true_positives + report.false_negatives == report.anomalous_invoices
    # Every field the rules cite must really be in the source data.
    assert report.grounding_problems == []
    assert report.grounding_rate == 1.0
    assert run.metadata["cost_usd"] == 0.0
    assert run.metadata["dataset"]["generator"]["seed"] == 321
    assert run.metadata["dataset"]["held_out_split"] is False

    target = save_run(run, tmp_path)
    assert {p.name for p in target.iterdir()} == {
        "run.json", "predictions.jsonl", "metrics.json", "per_invoice.csv", "summary.csv",
    }
    saved = json.loads((target / "metrics.json").read_text(encoding="utf-8"))
    assert saved["true_positives"] == report.true_positives
    with (target / "per_invoice.csv").open(encoding="utf-8", newline="") as handle:
        assert len(list(csv.DictReader(handle))) == report.invoices

    # Saved predictions score the same when read back.
    reloaded = load_predictions(target / "predictions.jsonl")
    assert reloaded == run.predictions
    assert cli.main(["score", str(generated / "dev"), str(target / "predictions.jsonl")]) == 0


def test_cli_evaluate_prints_json(capsys, tmp_path):
    code = cli.main(
        ["evaluate", str(DEMO_DATASET), "--json", "--bootstrap", "20", "--out", str(tmp_path)]
    )
    assert code == 0
    report = json.loads(capsys.readouterr().out)
    assert report["invoices"] == 120
    assert report["scorer_version"]
    assert len(list(tmp_path.iterdir())) == 1


def test_unknown_pipeline_and_bad_predictions_file(tmp_path):
    with pytest.raises(ValueError):
        run_experiment(DEMO_DATASET, pipeline="magic")
    bad = tmp_path / "predictions.jsonl"
    bad.write_text('{"not": "a finding"}\n', encoding="utf-8")
    with pytest.raises(ValueError):
        load_predictions(bad)
    assert cli.main(["score", str(DEMO_DATASET), str(bad)]) == 2
