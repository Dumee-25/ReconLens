"""End to end: import a dataset, reconcile it, save the run."""

import json

from app import cli
from app.schemas.findings import FindingType
from app.services.importer import import_directory
from app.services.reconcile import reconcile, reconcile_directory, save
from tests.conftest import DEMO_DATASET


def test_demo_dataset_reconciles_with_evidence():
    result = reconcile_directory(DEMO_DATASET)
    assert result.findings
    assert {f.type for f in result.findings} == set(FindingType)
    invoices = import_directory(DEMO_DATASET).dataset.invoices
    for finding in result.findings:
        assert finding.invoice_id in invoices
        assert finding.evidence
        assert finding.detection_method == "rule"
        assert (finding.amount_minor is None) or finding.amount_minor > 0


def test_results_are_deterministic():
    first = reconcile(import_directory(DEMO_DATASET))
    second = reconcile(import_directory(DEMO_DATASET))
    assert [f.model_dump() for f in first.findings] == [f.model_dump() for f in second.findings]
    assert [link.model_dump() for link in first.links] == [
        link.model_dump() for link in second.links
    ]


def test_summary_keeps_exposure_per_currency():
    summary = reconcile_directory(DEMO_DATASET).summary()
    assert list(summary["flagged_exposure_minor"]) == ["USD"]
    assert summary["findings"] == sum(summary["findings_by_type"].values())
    assert summary["pipeline"] == "rules"


def test_saved_run_can_be_read_back(tmp_path):
    result = reconcile_directory(DEMO_DATASET)
    target = save(result, tmp_path)
    assert target.name == result.run.run_id
    manifest = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["import_run"]["checksum"] == result.run.checksum
    assert manifest["config"]["price_tolerance_minor"] == 0
    findings = json.loads((target / "findings.json").read_text(encoding="utf-8"))
    assert len(findings) == len(result.findings)
    assert json.loads((target / "import_issues.json").read_text(encoding="utf-8")) == []
    assert json.loads((target / "links.json").read_text(encoding="utf-8"))


def test_cli_reconcile(tmp_path, capsys):
    code = cli.main(["reconcile", str(DEMO_DATASET), "--out", str(tmp_path), "--json"])
    assert code == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["record_counts"]["invoices"] == 120
    assert (tmp_path / summary["run_id"] / "findings.json").is_file()
