from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_demo_reconcile_returns_findings_with_evidence():
    response = client.post("/api/demo/reconcile")
    assert response.status_code == 200
    body = response.json()
    assert body["summary"]["record_counts"]["invoices"] == 120
    assert body["import_issues"] == []
    assert len(body["findings"]) == body["summary"]["findings"] > 0
    assert all(finding["evidence"] for finding in body["findings"])
    assert "Synthetic" in body["data_notice"]


def test_demo_reconcile_reports_a_missing_dataset(monkeypatch, tmp_path):
    monkeypatch.setenv("RECONLENS_DEMO_DIR", str(tmp_path / "nowhere"))
    assert client.post("/api/demo/reconcile").status_code == 503
