"""The application layer: persistence, analyses, review, export and the lab."""

from __future__ import annotations

import csv
import io
import shutil

import pytest
from fastapi.testclient import TestClient

from app.database import models as m
from app.database.session import session_factory
from app.llm.fake import FakeClient
from app.main import app
from app.services import lab, store
from app.services.importer import import_directory
from app.services.reconcile import reconcile
from tests.conftest import DEMO_DATASET, REPO_ROOT

PUBLISHED = REPO_ROOT / "results" / "experiments"


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def analysis(client):
    imported = client.post("/api/imports/demo").json()
    return client.post(f"/api/imports/{imported['id']}/analyses", json={"pipeline": "rules"}).json()


def finding_count(client, analysis) -> int:
    return client.get(f"/api/analyses/{analysis['id']}").json()["finding_count"]


def test_a_dataset_loaded_back_from_the_database_analyses_identically():
    imported = import_directory(DEMO_DATASET)
    expected = reconcile(imported)
    with session_factory()() as session:
        row = store.save_import(session, imported)
        loaded = store.load_dataset(session, row.id)
    assert loaded.record_counts() == imported.dataset.record_counts()
    assert loaded.invoices == imported.dataset.invoices
    assert loaded.po_lines == imported.dataset.po_lines
    again = reconcile(type(imported)(dataset=loaded, run=imported.run, issues=[]))
    assert [f.model_dump() for f in again.findings] == [f.model_dump() for f in expected.findings]


def test_loading_the_demo_twice_stores_it_once(client):
    first = client.post("/api/imports/demo").json()
    second = client.post("/api/imports/demo").json()
    assert first["id"] == second["id"]
    assert first["record_counts"]["invoices"] == 120
    assert len(client.get("/api/imports").json()) == 1


def test_rules_analysis_matches_the_pipeline_and_summarises(client, analysis):
    expected = reconcile(import_directory(DEMO_DATASET))
    assert analysis["status"] == "completed"
    assert analysis["finding_count"] == len(expected.findings)
    overview =client.get(f"/api/analyses/{analysis['id']}/overview").json()
    assert overview["findings"] == len(expected.findings)
    assert overview["flagged_invoices"] == len({f.invoice_id for f in expected.findings})
    assert overview["invoices"] == 120
    assert sum(group["findings"] for group in overview["by_type"]) == overview["findings"]
    assert sum(overview["by_status"].values()) == overview["findings"]
    assert overview["by_status"]["open"] == overview["findings"]
    total = sum(f.amount_minor or 0 for f in expected.findings)
    assert overview["exposure"]["USD"]["minor"] == total
    assert sum(month["invoices"] for month in overview["by_month"]) == 120
    assert "not a finding of fraud" in overview["notice"]


def test_transactions_can_be_searched_and_filtered(client, analysis):
    base = f"/api/analyses/{analysis['id']}/transactions"
    everything = client.get(base, params={"limit": 500}).json()
    assert everything["total"] == 120
    flagged = client.get(base, params={"flagged": "flagged", "limit": 500}).json()
    clear = client.get(base, params={"flagged": "clear", "limit": 500}).json()
    assert flagged["total"] + clear["total"] == 120
    assert all(item["finding_count"] > 0 for item in flagged["items"])
    one = everything["items"][0]
    found = client.get(base, params={"q": one["invoice_id"]}).json()
    assert [item["invoice_id"] for item in found["items"]] == [one["invoice_id"]]
    assert len(client.get(base, params={"limit": 10, "offset": 115}).json()["items"]) == 5
    unlinked = client.get(base, params={"link": "none", "limit": 500}).json()
    assert all(item["linked_po_id"] is None for item in unlinked["items"])
    certain = client.get(base, params={"link": "certain", "limit": 500}).json()
    assert certain["total"] > 0


def test_every_cited_field_can_be_found_in_the_documents_shown(client, analysis):
    findings = client.get(f"/api/analyses/{analysis['id']}/findings").json()["items"]
    assert findings
    for summary in findings:
        detail = client.get(f"/api/findings/{summary['id']}").json()
        shown = {}
        for document in detail["documents"]:
            for field in document["fields"]:
                shown[(field["record_type"], field["record_id"], field["field"])] = field["value"]
            for table in document["tables"]:
                for row in table["rows"]:
                    for field, value in row["cells"].items():
                        shown[(table["record_type"], row["record_id"], field)] = value
        for item in detail["finding"]["evidence"]:
            key = (item["record_type"], item["record_id"], item["field"])
            assert key in shown, (summary["type"], key)
            # Rules cite an empty field as "(blank)" so the citation is readable.
            expected = "" if item["value"] == "(blank)" else item["value"]
            assert shown[key] == expected, (summary["type"], key)


def test_findings_filter_and_sort_by_priority(client, analysis):
    base = f"/api/analyses/{analysis['id']}/findings"
    items = client.get(base).json()["items"]
    order = {"high": 0, "medium": 1, "low": 2}
    assert [order[i["severity"]] for i in items] == sorted(order[i["severity"]] for i in items)
    kind = items[0]["type"]
    filtered = client.get(base, params={"type": kind}).json()["items"]
    assert filtered and all(item["type"] == kind for item in filtered)


def test_a_review_decision_is_recorded_with_its_history(client, analysis):
    finding = client.get(f"/api/analyses/{analysis['id']}/findings").json()["items"][0]
    url = f"/api/findings/{finding['id']}/reviews"
    first = client.post(
        url, json={"decision": "needs_investigation", "reviewer": "Sam", "note": "check PO"}
    )
    assert first.status_code == 200
    second = client.post(url, json={"decision": "confirmed", "reviewer": "Alex"}).json()
    assert second["finding"]["status"] == "confirmed"
    assert [(r["previous_status"], r["decision"], r["reviewer"]) for r in second["reviews"]] == [
        ("open", "needs_investigation", "Sam"),
        ("needs_investigation", "confirmed", "Alex"),
    ]
    overview = client.get(f"/api/analyses/{analysis['id']}/overview").json()
    assert overview["by_status"]["confirmed"] == 1
    audit = client.get(f"/api/analyses/{analysis['id']}/audit").json()
    assert len(audit["reviews"]) == 2 and audit["reviews"][0]["note"] == "check PO"
    assert client.post(url, json={"decision": "confirmed", "reviewer": ""}).status_code == 422
    assert client.post(url, json={"decision": "fraud", "reviewer": "Sam"}).status_code == 422


def test_exports_carry_the_findings_and_the_review_history(client, analysis):
    finding = client.get(f"/api/analyses/{analysis['id']}/findings").json()["items"][0]
    client.post(
        f"/api/findings/{finding['id']}/reviews", json={"decision": "dismissed", "reviewer": "Sam"}
    )
    base = f"/api/analyses/{analysis['id']}/export"
    response = client.get(f"{base}/findings.csv")
    assert "attachment" in response.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(response.text)))
    assert len(rows) == finding_count(client, analysis)
    dismissed = [row for row in rows if row["status"] == "dismissed"]
    assert len(dismissed) == 1 and dismissed[0]["last_reviewer"] == "Sam"
    assert all(row["evidence"] for row in rows)
    exported = client.get(f"{base}/findings.json").json()
    assert len(exported["findings"]) == len(rows)
    assert "not a finding of fraud" in exported["notice"]
    audit = list(csv.DictReader(io.StringIO(client.get(f"{base}/audit.csv").text)))
    assert len(audit) == 1 and audit[0]["decision"] == "dismissed"


def test_settings_are_saved_and_used_by_the_next_analysis(client):
    settings = client.get("/api/settings").json()
    assert settings["detection"] == settings["detection_defaults"]
    settings["detection"]["price_tolerance_minor"] = 5_000_000
    saved = client.put(
        "/api/settings", json={"detection": settings["detection"], "llm": settings["llm"]}
    )
    assert saved.status_code == 200
    imported = client.post("/api/imports/demo").json()
    loose = client.post(f"/api/imports/{imported['id']}/analyses", json={}).json()
    assert loose["config"]["price_tolerance_minor"] == 5_000_000
    types = {
        item["type"]
        for item in client.get(f"/api/analyses/{loose['id']}/findings").json()["items"]
    }
    assert "price_mismatch" not in types
    bad = {
        "detection": {**settings["detection"], "fuzzy_po_min_score": "high"},
        "llm": settings["llm"],
    }
    assert client.put("/api/settings", json=bad).status_code == 422


def test_an_upload_is_imported_and_bad_uploads_are_refused(client):
    files = [
        ("files", (path.name, path.read_bytes(), "text/csv"))
        for path in sorted(DEMO_DATASET.glob("*.csv"))
        if path.name != "labels.csv"
    ]
    uploaded = client.post("/api/imports", files=files)
    assert uploaded.status_code == 200
    assert uploaded.json()["record_counts"]["invoices"] == 120
    nothing = client.post("/api/imports", files=[("files", ("notes.txt", b"hello", "text/plain"))])
    assert nothing.status_code == 400
    broken = client.post(
        "/api/imports", files=[("files", ("invoices.csv", b"a,b\n1,2\n", "text/csv"))]
    )
    assert broken.status_code == 422
    assert broken.json()["detail"]["issues"]
    assert len(client.get("/api/imports").json()) == 1


def test_unknown_ids_are_not_found(client, analysis):
    assert client.get("/api/analyses/999/overview").status_code == 404
    assert client.get("/api/findings/99999").status_code == 404
    assert client.get(f"/api/analyses/{analysis['id']}/transactions/NOPE").status_code == 404
    assert client.post("/api/imports/999/analyses", json={}).status_code == 404


def _run_with(respond, pipeline="hybrid"):
    with session_factory()() as session:
        row = store.save_import(session, import_directory(DEMO_DATASET))
        analysis = store.start_analysis(
            session, row, pipeline, client=FakeClient(respond), background=False
        )
        findings = session.query(m.FindingRow).filter_by(analysis_id=analysis.id).count()
        return analysis, findings


def test_a_hybrid_analysis_records_the_model_and_keeps_the_rules_findings():
    analysis, findings = _run_with(lambda _system, _user: {"matched_po_id": "", "findings": []})
    assert analysis.status == "completed", analysis.error
    assert analysis.llm["model"] == "fake"
    assert analysis.llm["model_calls"] > 0
    assert analysis.progress_total == analysis.progress_done > 0
    assert findings > 0


def test_a_model_that_never_answers_fails_the_analysis_instead_of_passing_it():
    analysis, findings = _run_with(lambda _system, _user: RuntimeError("connection refused"))
    assert analysis.status == "failed"
    assert "connection refused" in analysis.error
    assert findings == 0


def test_published_runs_are_indexed_with_their_failures(client, tmp_path):
    source = next(PUBLISHED.glob("hybrid-69e0162d-*"))
    shutil.copytree(source, tmp_path / "published" / source.name)
    listing = client.get("/api/experiments").json()
    assert [run["run_id"] for run in listing["runs"]] == [source.name]
    run = listing["runs"][0]
    assert run["held_out_split"] is True and run["origin"] == "published"
    assert (run["true_positives"], run["false_positives"], run["false_negatives"]) == (109, 3, 5)
    detail = client.get(f"/api/experiments/{source.name}").json()
    assert len(detail["failures"]) == 8
    wrong = [f for f in detail["failures"] if f["outcome"] == "false_positive"]
    assert len(wrong) == 3 and all(f["findings"] for f in wrong)
    # Indexing again adds nothing.
    assert len(client.get("/api/experiments").json()["runs"]) == 1


def test_a_run_launched_from_the_lab_is_scored_and_saved_locally():
    with session_factory()() as session:
        row = lab.launch(
            session, pipeline="rules", dataset_key="demo", sample=None, llm_seed=0,
            config=store.get_detection_config(session), llm_config=store.get_llm_config(session),
            background=False,
        )
        placeholder = row.run_id
        session.expire_all()
        runs = session.query(m.ExperimentRunRow).all()
        assert len(runs) == 1
        run = runs[0]
        assert run.run_id != placeholder
        assert run.status == "completed" and run.origin == "local"
        assert run.metrics["invoices"] == 120
        assert run.held_out_split is False
        assert (lab.local_dir() / run.run_id / "metrics.json").is_file()


def test_the_held_out_split_is_never_offered_for_launch(monkeypatch, tmp_path, generator_module):
    generator_module.generate(tmp_path / "generated" / "v9", seed=3, n_invoices=60)
    monkeypatch.setenv("RECONLENS_GENERATED_DIR", str(tmp_path / "generated"))
    assert [d["key"] for d in lab.datasets()] == ["demo", "v9-dev"]
    with session_factory()() as session, pytest.raises(ValueError):
        lab.launch(
            session, pipeline="rules", dataset_key="v9-test", sample=None, llm_seed=0,
            config=store.get_detection_config(session), llm_config=store.get_llm_config(session),
            background=False,
        )
