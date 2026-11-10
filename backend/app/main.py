"""HTTP API. Deliberately small for now: health, and a one-call demo run."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, HTTPException

from app.services.reconcile import reconcile_directory

DEFAULT_DEMO_DIR = Path(__file__).resolve().parents[2] / "datasets" / "samples" / "demo"

app = FastAPI(
    title="ReconLens",
    version="0.1.0",
    description="Flags financial discrepancies for human review. A flag is not a finding of fraud.",
)


def demo_dir() -> Path:
    return Path(os.environ.get("RECONLENS_DEMO_DIR", DEFAULT_DEMO_DIR))


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/api/demo/reconcile")
def reconcile_demo() -> dict:
    """Import the bundled synthetic dataset and run the rules pipeline on it."""
    directory = demo_dir()
    if not directory.is_dir():
        raise HTTPException(status_code=503, detail=f"demo dataset not found at {directory}")
    result = reconcile_directory(directory)
    return {
        "data_notice": "Synthetic demo data. Amounts are flagged exposure, not confirmed loss.",
        "summary": result.summary(),
        "import_issues": [issue.model_dump(mode="json") for issue in result.issues],
        "findings": [finding.model_dump(mode="json") for finding in result.findings],
    }
