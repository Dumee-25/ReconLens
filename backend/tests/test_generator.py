"""The synthetic data generator: reproducible, importable, honestly labelled."""

import csv
import json
from pathlib import Path

import pytest

from app.services.importer import import_directory
from app.services.reconcile import reconcile


def _labels(directory: Path) -> list[dict]:
    with (directory / "labels.csv").open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _file_bytes(directory: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(directory)): p.read_bytes() for p in directory.rglob("*") if p.is_file()
    }


@pytest.fixture(scope="module")
def split_dataset(generator_module, tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("generated")
    generator_module.generate(out, seed=1234, n_invoices=300)
    return out


def test_same_seed_gives_identical_bytes(generator_module, tmp_path):
    generator_module.generate(tmp_path / "a", seed=99, n_invoices=120)
    generator_module.generate(tmp_path / "b", seed=99, n_invoices=120)
    generator_module.generate(tmp_path / "c", seed=100, n_invoices=120)
    assert _file_bytes(tmp_path / "a") == _file_bytes(tmp_path / "b")
    assert _file_bytes(tmp_path / "a") != _file_bytes(tmp_path / "c")


def test_requested_invoice_count_is_exact(split_dataset):
    manifest = json.loads((split_dataset / "manifest.json").read_text(encoding="utf-8"))
    dev, test = manifest["splits"]["dev"], manifest["splits"]["test"]
    assert dev["invoices"] + test["invoices"] == 300
    assert manifest["seed"] == 1234
    assert manifest["generator_version"]


@pytest.mark.parametrize("split", ["dev", "test"])
def test_each_split_imports_without_issues(split_dataset, split):
    result = import_directory(split_dataset / split)
    assert result.issues == []
    assert result.run.status == "completed"


@pytest.mark.parametrize("split", ["dev", "test"])
def test_every_invoice_has_exactly_one_label(split_dataset, split):
    directory = split_dataset / split
    labels = _labels(directory)
    invoice_ids = set(import_directory(directory).dataset.invoices)
    assert sorted(label["invoice_id"] for label in labels) == sorted(invoice_ids)
    for label in labels:
        assert (label["category"] == "none") == (label["is_anomaly"] == "false")


def test_splits_share_no_invoices_and_together_cover_every_scenario(
    generator_module, split_dataset
):
    dev, test = _labels(split_dataset / "dev"), _labels(split_dataset / "test")
    assert not {row["invoice_id"] for row in dev} & {row["invoice_id"] for row in test}
    expected = {"clean", *generator_module.VALID_SCENARIOS, *generator_module.ANOMALY_SCENARIOS}
    seen = {row["scenario"].removesuffix("_original") for row in dev + test}
    assert seen == expected
    for labels in (dev, test):
        assert any(row["is_anomaly"] == "true" for row in labels)
        assert any(row["is_anomaly"] == "false" for row in labels)


def test_all_eight_categories_are_planted(split_dataset):
    categories = {row["category"] for row in _labels(split_dataset / "dev")} - {"none"}
    assert categories == {
        "duplicate_invoice", "near_duplicate", "price_mismatch", "quantity_mismatch",
        "payment_mismatch", "missing_po", "total_inconsistency", "supplier_inconsistency",
    }


def test_clean_invoices_raise_no_flags(split_dataset):
    """Rules must stay silent on records the generator left fully reconciled.

    This checks the development split only; the test split stays unopened by
    anything that could influence the rules.
    """
    directory = split_dataset / "dev"
    result = reconcile(import_directory(directory))
    clean = {row["invoice_id"] for row in _labels(directory) if row["scenario"] == "clean"}
    assert clean
    assert [f for f in result.findings if f.invoice_id in clean] == []


def test_single_dataset_mode(generator_module, tmp_path):
    manifest = generator_module.generate(tmp_path, seed=7, n_invoices=120, single=True)
    assert manifest["dataset"]["invoices"] == 120
    assert (tmp_path / "invoices.csv").is_file()
    assert not (tmp_path / "dev").exists()


def test_too_few_invoices_is_an_error(generator_module, tmp_path):
    with pytest.raises(ValueError):
        generator_module.generate(tmp_path, seed=1, n_invoices=10)


def test_committed_demo_sample_matches_the_generator(generator_module, tmp_path):
    from tests.conftest import DEMO_DATASET

    generator_module.generate(tmp_path, seed=7, n_invoices=120, single=True)
    assert _file_bytes(tmp_path) == _file_bytes(DEMO_DATASET)


def test_valid_invoices_are_arithmetically_consistent(split_dataset):
    """Per-unit billing, part billing and discounts must not break the sums."""
    directory = split_dataset / "dev"
    result = reconcile(import_directory(directory))
    valid = {row["invoice_id"] for row in _labels(directory) if row["is_anomaly"] == "false"}
    broken = [
        f for f in result.findings
        if f.invoice_id in valid and f.type.value == "total_inconsistency"
    ]
    assert broken == []


def test_anomaly_labels_carry_evidence_and_a_positive_amount(split_dataset):
    for split in ("dev", "test"):
        for row in _labels(split_dataset / split):
            if row["is_anomaly"] == "true":
                assert row["expected_evidence"]
                assert row["amount"] == "" or float(row["amount"]) > 0
            else:
                assert row["amount"] == "" and row["expected_evidence"] == ""


def test_second_vendor_records_are_written_for_cross_vendor_duplicates(split_dataset):
    for split in ("dev", "test"):
        directory = split_dataset / split
        data = import_directory(directory).dataset
        rows = [r for r in _labels(directory) if r["scenario"] == "duplicate_across_vendor_records"]
        for row in rows:
            copy = data.invoices[row["invoice_id"]]
            original = data.invoices[row["related_record_ids"]]
            assert copy.vendor_id != original.vendor_id
            assert copy.vendor_id in data.vendors
            assert copy.total_minor == original.total_minor
