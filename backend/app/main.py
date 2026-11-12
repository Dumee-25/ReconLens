"""HTTP API entry point."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import router
from app.database.session import session_factory
from app.services import lab, store
from app.services.reconcile import reconcile_directory

# With no origins configured, any port on this machine may call the API, which is
# what local development and the Docker setup need.
LOCAL_ORIGINS = r"http://(localhost|127\.0\.0\.1)(:\d+)?"
CONFIGURED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("RECONLENS_CORS_ORIGINS", "").split(",")
    if origin.strip()
]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    with session_factory()() as session:
        store.mark_interrupted(session)
        lab.sync(session)
    yield


app = FastAPI(
    title="ReconLens",
    version="0.2.0",
    description="Flags financial discrepancies for human review. A flag is not a finding of fraud.",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=CONFIGURED_ORIGINS,
    allow_origin_regex=None if CONFIGURED_ORIGINS else LOCAL_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["Content-Disposition"],
)
app.include_router(router)


@app.get("/health")
def health() -> dict:
    return {"status": "ok"}


@app.post("/api/demo/reconcile")
def reconcile_demo() -> dict:
    """Run the rules pipeline on the bundled dataset without saving anything."""
    directory = lab.demo_dir()
    if not directory.is_dir():
        raise HTTPException(status_code=503, detail=f"demo dataset not found at {directory}")
    result = reconcile_directory(directory)
    return {
        "data_notice": "Synthetic demo data. Amounts are flagged exposure, not confirmed loss.",
        "summary": result.summary(),
        "import_issues": [issue.model_dump(mode="json") for issue in result.issues],
        "findings": [finding.model_dump(mode="json") for finding in result.findings],
    }
