"""HTTP endpoints for the application."""

from __future__ import annotations

import csv
import io
import json
import urllib.error
import urllib.request
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import models as m
from app.database.session import get_session
from app.llm.base import LLMConfig
from app.schemas.findings import DetectionConfig, FindingStatus
from app.services import lab, store, views
from app.services.importer import FILE_COLUMNS, OPTIONAL_FILES, import_directory, import_files

router = APIRouter(prefix="/api")
Db = Annotated[Session, Depends(get_session)]

MAX_UPLOAD_BYTES = 20 * 1024 * 1024


def _get(session: Session, row_class, key, what: str):
    row = session.get(row_class, key)
    if row is None:
        raise HTTPException(status_code=404, detail=f"{what} {key} not found")
    return row


def _analysis(session: Session, analysis_id: int) -> m.AnalysisRow:
    return _get(session, m.AnalysisRow, analysis_id, "analysis")


# --- imports --------------------------------------------------------------------


@router.get("/imports")
def list_imports(session: Db) -> list[dict]:
    rows = session.scalars(select(m.ImportRunRow).order_by(m.ImportRunRow.id.desc()))
    return [views.import_json(row) for row in rows]


@router.get("/imports/template")
def import_template() -> dict:
    """The CSV files an upload needs, and their columns."""
    return {
        "files": [
            {
                "name": name,
                "required": name not in OPTIONAL_FILES,
                "required_columns": list(required),
                "optional_columns": list(optional),
            }
            for name, (required, optional) in FILE_COLUMNS.items()
        ]
    }


@router.get("/imports/{import_id}")
def get_import(import_id: int, session: Db) -> dict:
    row = _get(session, m.ImportRunRow, import_id, "import")
    return {**views.import_json(row), "issues": row.issues}


@router.post("/imports/demo")
def import_demo(session: Db) -> dict:
    """Load the bundled synthetic dataset."""
    directory = lab.demo_dir()
    if not directory.is_dir():
        raise HTTPException(status_code=503, detail=f"demo dataset not found at {directory}")
    imported = import_directory(directory)
    imported.run.source = "Demo dataset (synthetic)"
    row = store.save_import(session, imported, is_demo=True)
    return {**views.import_json(row), "issues": row.issues}


@router.post("/imports")
async def upload_import(files: Annotated[list[UploadFile], File()], session: Db) -> dict:
    """Import a set of CSV files. Rows that fail validation are reported, not repaired."""
    contents: dict[str, bytes] = {}
    unknown = []
    total = 0
    for upload in files:
        name = (upload.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
        if name not in FILE_COLUMNS:
            unknown.append(name)
            continue
        data = await upload.read()
        total += len(data)
        if total > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="upload is larger than 20 MB")
        contents[name] = data
    if not contents:
        raise HTTPException(
            status_code=400,
            detail="no recognised CSV files. Expected: " + ", ".join(FILE_COLUMNS),
        )
    imported = import_files(contents, source="Uploaded: " + ", ".join(sorted(contents)))
    if imported.run.status == "failed":
        raise HTTPException(
            status_code=422,
            detail={
                "message": "The import failed and nothing was saved.",
                "issues": [issue.model_dump(mode="json") for issue in imported.issues],
            },
        )
    row = store.save_import(session, imported)
    return {**views.import_json(row), "issues": row.issues, "ignored_files": unknown}


# --- analyses -------------------------------------------------------------------


class AnalysisRequest(BaseModel):
    pipeline: Literal["rules", "hybrid", "llm"] = "rules"


def _finding_counts(session: Session) -> dict[int, int]:
    return dict(
        session.execute(
            select(m.FindingRow.analysis_id, func.count()).group_by(m.FindingRow.analysis_id)
        ).all()
    )


@router.get("/analyses")
def list_analyses(session: Db) -> list[dict]:
    counts = _finding_counts(session)
    rows = session.scalars(select(m.AnalysisRow).order_by(m.AnalysisRow.id.desc()))
    return [views.analysis_json(row, counts.get(row.id, 0)) for row in rows]


@router.post("/imports/{import_id}/analyses")
def create_analysis(import_id: int, body: AnalysisRequest, session: Db) -> dict:
    import_run = _get(session, m.ImportRunRow, import_id, "import")
    try:
        analysis = store.start_analysis(session, import_run, body.pipeline)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    count = session.scalar(
        select(func.count())
        .select_from(m.FindingRow)
        .where(m.FindingRow.analysis_id == analysis.id)
    )
    return views.analysis_json(analysis, count)


@router.get("/analyses/{analysis_id}")
def get_analysis(analysis_id: int, session: Db) -> dict:
    row = _analysis(session, analysis_id)
    count = session.scalar(
        select(func.count()).select_from(m.FindingRow).where(m.FindingRow.analysis_id == row.id)
    )
    return views.analysis_json(row, count)


@router.get("/analyses/{analysis_id}/overview")
def get_overview(analysis_id: int, session: Db) -> dict:
    return views.overview(session, _analysis(session, analysis_id))


@router.get("/analyses/{analysis_id}/transactions")
def list_transactions(
    analysis_id: int,
    session: Db,
    q: str = "",
    flagged: Literal["all", "flagged", "clear"] = "all",
    link: Literal["all", "certain", "inferred", "none"] = "all",
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> dict:
    rows = views.transactions(session, _analysis(session, analysis_id))
    needle = q.strip().lower()
    if needle:
        rows = [
            r for r in rows
            if needle in " ".join(
                str(r[k] or "")
                for k in ("invoice_id", "invoice_number", "vendor_id", "vendor_name",
                          "po_reference", "linked_po_id")
            ).lower()
        ]
    if flagged != "all":
        rows = [r for r in rows if (r["finding_count"] > 0) == (flagged == "flagged")]
    if link == "none":
        rows = [r for r in rows if r["linked_po_id"] is None]
    elif link == "certain":
        rows = [r for r in rows if r["link_method"] in ("exact_id", "normalized_id")]
    elif link == "inferred":
        rows = [r for r in rows if r["link_method"] == "fuzzy_lines"]
    return {"total": len(rows), "items": rows[offset : offset + limit]}


@router.get("/analyses/{analysis_id}/transactions/{invoice_id}")
def get_transaction(analysis_id: int, invoice_id: str, session: Db) -> dict:
    analysis = _analysis(session, analysis_id)
    documents = views.documents_for(session, analysis, invoice_id)
    if not documents:
        raise HTTPException(status_code=404, detail=f"invoice {invoice_id} not found")
    names = views.vendor_names(session, analysis.import_id)
    findings = session.scalars(
        select(m.FindingRow).where(
            m.FindingRow.analysis_id == analysis.id, m.FindingRow.invoice_id == invoice_id
        )
    )
    return {
        "invoice_id": invoice_id,
        "link": views.invoice_link(session, analysis.id, invoice_id),
        "documents": documents,
        "findings": [views.finding_json(f, names) for f in findings],
    }


# --- findings and review --------------------------------------------------------


@router.get("/analyses/{analysis_id}/findings")
def list_findings(
    analysis_id: int,
    session: Db,
    type: str = "",
    status: str = "",
    severity: str = "",
    q: str = "",
) -> dict:
    analysis = _analysis(session, analysis_id)
    names = views.vendor_names(session, analysis.import_id)
    query = select(m.FindingRow).where(m.FindingRow.analysis_id == analysis.id)
    for column, value in (("type", type), ("status", status), ("severity", severity)):
        if value:
            query = query.where(getattr(m.FindingRow, column) == value)
    rows = [views.finding_json(row, names) for row in session.scalars(query)]
    needle = q.strip().lower()
    if needle:
        rows = [
            r for r in rows
            if needle in f"{r['invoice_id']} {r['vendor_id']} {r['vendor_name'] or ''}".lower()
        ]
    rows.sort(
        key=lambda r: (views.SEVERITY_ORDER.get(r["severity"], 9), -(r["amount_minor"] or 0), r["id"])
    )
    return {"total": len(rows), "items": rows}


def _finding(session: Session, finding_pk: int) -> m.FindingRow:
    return _get(session, m.FindingRow, finding_pk, "finding")


@router.get("/findings/{finding_pk}")
def get_finding(finding_pk: int, session: Db) -> dict:
    row = _finding(session, finding_pk)
    analysis = _analysis(session, row.analysis_id)
    names = views.vendor_names(session, analysis.import_id)
    cited = [item["record_id"] for item in row.evidence]
    return {
        "finding": views.finding_json(row, names),
        "analysis": views.analysis_json(analysis),
        "link": views.invoice_link(session, analysis.id, row.invoice_id),
        "documents": views.documents_for(
            session, analysis, row.invoice_id, list(row.related_record_ids) + cited
        ),
        "reviews": [views.review_json(action) for action in row.reviews],
        "notice": views.NOTICE,
    }


class ReviewRequest(BaseModel):
    decision: Literal["confirmed", "dismissed", "needs_investigation", "open"]
    reviewer: str = Field(min_length=1, max_length=80)
    note: str = Field(default="", max_length=2000)


@router.post("/findings/{finding_pk}/reviews")
def review_finding(finding_pk: int, body: ReviewRequest, session: Db) -> dict:
    """Record a reviewer's decision. Earlier decisions are kept as history."""
    row = _finding(session, finding_pk)
    action = m.ReviewActionRow(
        finding_pk=row.id,
        decision=body.decision,
        previous_status=row.status,
        reviewer=body.reviewer.strip(),
        note=body.note.strip(),
        created_at=datetime.now(UTC),
    )
    row.status = FindingStatus(body.decision).value
    session.add(action)
    session.commit()
    session.refresh(row)
    return {
        "finding": views.finding_json(row),
        "reviews": [views.review_json(a) for a in row.reviews],
    }


# --- export ---------------------------------------------------------------------


def _export_rows(session: Session, analysis: m.AnalysisRow) -> list[dict]:
    names = views.vendor_names(session, analysis.import_id)
    rows = session.scalars(
        select(m.FindingRow).where(m.FindingRow.analysis_id == analysis.id).order_by(m.FindingRow.id)
    )
    out = []
    for row in rows:
        last = row.reviews[-1] if row.reviews else None
        out.append(
            {
                **views.finding_json(row, names),
                "last_reviewer": last.reviewer if last else None,
                "last_reviewed_at": views.iso(last.created_at) if last else None,
                "last_review_note": last.note if last else None,
                "reviews": [views.review_json(a) for a in row.reviews],
            }
        )
    return out


def _download(text: str, media_type: str, filename: str) -> Response:
    return Response(
        content=text.encode("utf-8"),
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _csv(columns: list[str], rows: list[dict]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return buffer.getvalue()


@router.get("/analyses/{analysis_id}/export/findings.{fmt}")
def export_findings(analysis_id: int, fmt: Literal["csv", "json"], session: Db) -> Response:
    analysis = _analysis(session, analysis_id)
    rows = _export_rows(session, analysis)
    name = f"reconlens-findings-analysis-{analysis.id}.{fmt}"
    if fmt == "json":
        payload = {
            "notice": views.NOTICE,
            "analysis": views.analysis_json(analysis, len(rows)),
            "findings": rows,
        }
        return _download(json.dumps(payload, indent=2), "application/json", name)
    flat = [
        {
            **row,
            "amount": row["amount_display"] or "",
            "related_record_ids": "; ".join(row["related_record_ids"]),
            "evidence": "; ".join(
                f"{e['record_type']} {e['record_id']} {e['field']}={e['value']}"
                for e in row["evidence"]
            ),
        }
        for row in rows
    ]
    columns = [
        "finding_id", "type", "severity", "status", "invoice_id", "vendor_id", "vendor_name",
        "amount", "amount_minor", "currency", "detection_method", "pipeline", "link_method",
        "link_confidence", "related_record_ids", "evidence", "explanation", "last_reviewer",
        "last_reviewed_at", "last_review_note",
    ]
    return _download(_csv(columns, flat), "text/csv", name)


def _audit_rows(session: Session, analysis: m.AnalysisRow) -> list[dict]:
    rows = session.execute(
        select(m.ReviewActionRow, m.FindingRow)
        .join(m.FindingRow, m.ReviewActionRow.finding_pk == m.FindingRow.id)
        .where(m.FindingRow.analysis_id == analysis.id)
        .order_by(m.ReviewActionRow.id)
    ).all()
    return [
        {
            "created_at": views.iso(action.created_at),
            "reviewer": action.reviewer,
            "finding_pk": finding.id,
            "finding_id": finding.finding_id,
            "invoice_id": finding.invoice_id,
            "type": finding.type,
            "previous_status": action.previous_status,
            "decision": action.decision,
            "note": action.note,
        }
        for action, finding in rows
    ]


@router.get("/analyses/{analysis_id}/audit")
def audit_trail(analysis_id: int, session: Db) -> dict:
    analysis = _analysis(session, analysis_id)
    return {
        "analysis": views.analysis_json(analysis),
        "import": {**views.import_json(analysis.import_run), "issues": analysis.import_run.issues},
        "reviews": _audit_rows(session, analysis),
    }


@router.get("/analyses/{analysis_id}/export/audit.csv")
def export_audit(analysis_id: int, session: Db) -> Response:
    analysis = _analysis(session, analysis_id)
    rows = _audit_rows(session, analysis)
    columns = list(rows[0]) if rows else [
        "created_at", "reviewer", "finding_pk", "finding_id", "invoice_id", "type",
        "previous_status", "decision", "note",
    ]
    return _download(
        _csv(columns, rows), "text/csv", f"reconlens-review-history-analysis-{analysis.id}.csv"
    )


# --- settings -------------------------------------------------------------------


class LLMSettings(BaseModel):
    model: str = Field(min_length=1)
    base_url: str = Field(min_length=1)
    max_calls: int | None = Field(default=None, ge=1)
    max_retries: int = Field(default=1, ge=0, le=5)
    timeout_seconds: float = Field(default=300.0, gt=0)


class SettingsBody(BaseModel):
    detection: DetectionConfig
    llm: LLMSettings


def _settings(session: Session) -> dict:
    llm = store.get_llm_config(session)
    return {
        "detection": store.get_detection_config(session).model_dump(mode="json"),
        "detection_defaults": DetectionConfig().model_dump(mode="json"),
        "llm": LLMSettings(**llm.model_dump(include=set(LLMSettings.model_fields))).model_dump(),
        "llm_fixed": {"provider": llm.provider, "temperature": llm.temperature},
    }


@router.get("/settings")
def get_settings(session: Db) -> dict:
    return _settings(session)


@router.put("/settings")
def put_settings(body: SettingsBody, session: Db) -> dict:
    store.put_setting(session, "detection", body.detection.model_dump(mode="json"))
    merged = LLMConfig(**{**store.default_llm_config().model_dump(), **body.llm.model_dump()})
    store.put_setting(session, "llm", merged.model_dump(mode="json"))
    return _settings(session)


@router.get("/llm/status")
def llm_status(session: Db) -> dict:
    """Whether the local model server answers, and whether the model is installed."""
    config = store.get_llm_config(session)
    result = {"provider": config.provider, "model": config.model, "base_url": config.base_url}
    try:
        with urllib.request.urlopen(config.base_url.rstrip("/") + "/api/tags", timeout=3) as reply:
            names = [item.get("name") for item in json.load(reply).get("models", [])]
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return {**result, "reachable": False, "model_available": False, "detail": str(exc)}
    return {**result, "reachable": True, "model_available": config.model in names}


# --- experiment lab -------------------------------------------------------------


def _experiment_json(row: m.ExperimentRunRow, *, full: bool = False) -> dict:
    metrics = row.metrics or {}
    llm = (row.run_metadata or {}).get("llm") or {}
    dataset = (row.run_metadata or {}).get("dataset") or {}
    body = {
        "run_id": row.run_id,
        "pipeline": row.pipeline,
        "model": row.model,
        "llm_seed": row.llm_seed,
        "status": row.status,
        "origin": row.origin,
        "held_out_split": row.held_out_split,
        "dataset_path": row.dataset_path,
        "dataset_checksum": row.dataset_checksum,
        "generator": row.generator,
        "sample": dataset.get("sample"),
        "started_at": views.iso(row.started_at),
        "seconds": row.seconds,
        "cost_usd": row.cost_usd,
        "progress_done": row.progress_done,
        "progress_total": row.progress_total,
        "error": row.error,
        "invoices": metrics.get("invoices"),
        "anomalous_invoices": metrics.get("anomalous_invoices"),
        "true_positives": metrics.get("true_positives"),
        "false_positives": metrics.get("false_positives"),
        "false_negatives": metrics.get("false_negatives"),
        "precision": metrics.get("precision"),
        "recall": metrics.get("recall"),
        "f1": metrics.get("f1"),
        "false_positive_rate": metrics.get("false_positive_rate"),
        "manual_review_invoices": metrics.get("manual_review_invoices"),
        "amount_accuracy": metrics.get("amount_accuracy"),
        "grounding_rate": metrics.get("grounding_rate"),
        "model_calls": llm.get("model_calls"),
        "replies_from_cache": llm.get("replies_from_cache"),
        "invoices_failed": llm.get("invoices_failed"),
        "input_tokens": llm.get("input_tokens"),
        "output_tokens": llm.get("output_tokens"),
        "escalated_invoices": llm.get("escalated_invoices"),
    }
    if full:
        body["metrics"] = metrics
        body["run_metadata"] = row.run_metadata
    return body


@router.get("/experiments")
def list_experiments(session: Db) -> dict:
    lab.sync(session)
    rows = session.scalars(
        select(m.ExperimentRunRow).order_by(m.ExperimentRunRow.started_at.desc())
    )
    return {
        "notice": "Synthetic benchmark figures from recorded runs. Not real-world savings.",
        "datasets": lab.datasets(),
        "runs": [_experiment_json(row) for row in rows],
    }


class ExperimentRequest(BaseModel):
    pipeline: Literal["rules", "hybrid", "llm"] = "rules"
    dataset: str = "demo"
    sample: int | None = Field(default=None, ge=1)
    llm_seed: int = 0


@router.post("/experiments")
def launch_experiment(body: ExperimentRequest, session: Db) -> dict:
    try:
        row = lab.launch(
            session,
            pipeline=body.pipeline,
            dataset_key=body.dataset,
            sample=body.sample,
            llm_seed=body.llm_seed,
            config=store.get_detection_config(session),
            llm_config=store.get_llm_config(session),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _experiment_json(row)


@router.get("/experiments/{run_id}")
def get_experiment(run_id: str, session: Db) -> dict:
    row = _get(session, m.ExperimentRunRow, run_id, "experiment run")
    predictions = [
        p
        for p in session.scalars(
            select(m.ExperimentPredictionRow)
            .where(m.ExperimentPredictionRow.run_id == run_id)
            .order_by(m.ExperimentPredictionRow.scenario, m.ExperimentPredictionRow.invoice_id)
        )
        # A wrong extra flag on a correctly caught invoice is still an error.
        if p.outcome in ("false_positive", "false_negative") or p.extra_types
    ]
    return {
        **_experiment_json(row, full=True),
        "failures": [
            {
                "invoice_id": p.invoice_id,
                "scenario": p.scenario,
                "expected": p.expected,
                "predicted": p.predicted,
                "outcome": p.outcome,
                "extra_types": p.extra_types,
                "findings": p.findings,
            }
            for p in predictions
        ],
    }
