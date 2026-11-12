"""Save imports and analyses to the database, and load them back."""

from __future__ import annotations

import os
import threading
import time
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.database import models as m
from app.database.session import data_dir, session_factory
from app.detectors import rules
from app.detectors.hybrid import run_hybrid
from app.detectors.llm import PROMPT_VERSION, LLMDetector, prompt_fingerprint
from app.llm.base import LLMClient, LLMConfig, make_client
from app.schemas.findings import DetectionConfig, Finding, RecordLink
from app.schemas.records import (
    Dataset,
    GoodsReceipt,
    Invoice,
    InvoiceLine,
    Payment,
    POAmendment,
    POLine,
    PurchaseOrder,
    ReceiptLine,
    Vendor,
)
from app.services.importer import ImportResult
from app.services.matching import match_records

PIPELINES = ("rules", "hybrid", "llm")

# (row class, record class, how the dataset holds them)
_TABLES: list[tuple[type, type, str]] = [
    (m.VendorRow, Vendor, "vendors"),
    (m.PurchaseOrderRow, PurchaseOrder, "purchase_orders"),
    (m.POLineRow, POLine, "po_lines"),
    (m.POAmendmentRow, POAmendment, "po_amendments"),
    (m.GoodsReceiptRow, GoodsReceipt, "goods_receipts"),
    (m.ReceiptLineRow, ReceiptLine, "receipt_lines"),
    (m.InvoiceRow, Invoice, "invoices"),
    (m.InvoiceLineRow, InvoiceLine, "invoice_lines"),
    (m.PaymentRow, Payment, "payments"),
]
_SINGLE = {"vendors": "vendor_id", "purchase_orders": "po_id", "goods_receipts": "receipt_id",
           "invoices": "invoice_id"}
_GROUPED = {"po_lines": "po_id", "po_amendments": "po_id", "receipt_lines": "receipt_id",
            "invoice_lines": "invoice_id", "payments": "invoice_id"}


def _to_row(row_class: type, import_id: int, record) -> object:
    values = {
        name: (str(value) if isinstance(value, Decimal) else value)
        for name, value in record.model_dump().items()
    }
    return row_class(import_id=import_id, **values)


def _to_record(record_class: type, row) -> object:
    return record_class(**{name: getattr(row, name) for name in record_class.model_fields})


def find_import_by_checksum(session: Session, checksum: str) -> m.ImportRunRow | None:
    return session.scalar(select(m.ImportRunRow).where(m.ImportRunRow.checksum == checksum))


def save_import(session: Session, imported: ImportResult, *, is_demo: bool = False) -> m.ImportRunRow:
    """Store an import and all its records. The same files are stored once."""
    existing = find_import_by_checksum(session, imported.run.checksum)
    if existing is not None:
        return existing
    run = m.ImportRunRow(
        run_id=imported.run.run_id,
        source=imported.run.source,
        checksum=imported.run.checksum,
        imported_at=imported.run.imported_at,
        status=imported.run.status,
        record_counts=imported.run.record_counts,
        issues=[issue.model_dump(mode="json") for issue in imported.issues],
        is_demo=is_demo,
    )
    session.add(run)
    session.flush()
    for row_class, _record_class, attribute in _TABLES:
        held = getattr(imported.dataset, attribute)
        if attribute in _SINGLE:
            records = list(held.values())
        else:
            records = [record for group in held.values() for record in group]
        session.add_all(_to_row(row_class, run.id, record) for record in records)
        session.flush()
    session.commit()
    return run


def load_dataset(session: Session, import_id: int) -> Dataset:
    """Rebuild the in-memory dataset exactly as it was imported."""
    data = Dataset()
    for row_class, record_class, attribute in _TABLES:
        rows = session.scalars(
            select(row_class).where(row_class.import_id == import_id).order_by(row_class.seq)
        )
        held = getattr(data, attribute)
        for row in rows:
            record = _to_record(record_class, row)
            if attribute in _SINGLE:
                held[getattr(record, _SINGLE[attribute])] = record
            else:
                held.setdefault(getattr(record, _GROUPED[attribute]), []).append(record)
    return data


# --- settings -----------------------------------------------------------------


def get_detection_config(session: Session) -> DetectionConfig:
    row = session.get(m.SettingRow, "detection")
    return DetectionConfig(**row.value) if row else DetectionConfig()


def default_llm_config() -> LLMConfig:
    """The model settings before anyone changes them, from the environment."""
    overrides = {
        "model": os.environ.get("LLM_MODEL", "").strip(),
        "base_url": os.environ.get("LLM_BASE_URL", "").strip(),
    }
    return LLMConfig(**{key: value for key, value in overrides.items() if value})


def get_llm_config(session: Session) -> LLMConfig:
    row = session.get(m.SettingRow, "llm")
    return LLMConfig(**row.value) if row else default_llm_config()


def put_setting(session: Session, key: str, value: dict) -> None:
    row = session.get(m.SettingRow, key)
    if row is None:
        session.add(m.SettingRow(key=key, value=value))
    else:
        row.value = value
    session.commit()


# --- analyses -----------------------------------------------------------------


def _finding_row(analysis_id: int, finding: Finding) -> m.FindingRow:
    values = finding.model_dump(mode="json")
    return m.FindingRow(analysis_id=analysis_id, **values)


def _store_results(
    session: Session, analysis: m.AnalysisRow, links: list[RecordLink], findings: list[Finding]
) -> None:
    session.execute(delete(m.RecordLinkRow).where(m.RecordLinkRow.analysis_id == analysis.id))
    session.add_all(
        m.RecordLinkRow(analysis_id=analysis.id, **link.model_dump()) for link in links
    )
    session.add_all(_finding_row(analysis.id, finding) for finding in findings)


def _run_pipeline(
    session: Session,
    analysis: m.AnalysisRow,
    llm_config: LLMConfig,
    client: LLMClient | None,
) -> None:
    """Run the analysis's pipeline and store its links and findings."""
    started = time.perf_counter()
    data = load_dataset(session, analysis.import_id)
    config = DetectionConfig(**analysis.config)
    matches = match_records(data, config)
    llm_block: dict | None = None

    if analysis.pipeline == "rules":
        findings = rules.detect(data, matches, config)
    else:
        client = client or make_client(llm_config)
        checksum = analysis.import_run.checksum

        def progress(done: int, total: int) -> None:
            analysis.progress_done, analysis.progress_total = done, total
            session.commit()

        cache = Path(data_dir()) / "cache" / (
            f"{analysis.pipeline}-{checksum[:8]}-seed{llm_config.seed}"
            f"-prompt{prompt_fingerprint()}.jsonl"
        )
        cache.parent.mkdir(parents=True, exist_ok=True)
        detector = LLMDetector(
            data, client, llm_config, config,
            pipeline=analysis.pipeline, cache_path=cache, progress=progress,
        )
        llm_block = {
            "provider": llm_config.provider,
            "model": client.model,
            "settings": llm_config.model_dump(mode="json"),
            "prompt_version": PROMPT_VERSION,
            "prompt_fingerprint": prompt_fingerprint(),
        }
        if analysis.pipeline == "llm":
            run = detector.review(sorted(data.invoices))
            findings, reviews = run.findings, run.reviews
            llm_block.update(run.totals())
        else:
            hybrid = run_hybrid(data, detector, config)
            findings, reviews = hybrid.findings, hybrid.llm.reviews
            llm_block.update(hybrid.llm.totals())
            llm_block["escalated_invoices"] = len(hybrid.escalations)
        llm_block["failed_invoice_ids"] = [r.invoice_id for r in reviews if r.status == "failed"]
        llm_block["skipped_invoice_ids"] = [
            r.invoice_id for r in reviews if r.status == "skipped_budget"
        ]
        if reviews and all(r.status == "failed" for r in reviews):
            first = next((r.error for r in reviews if r.error), "no reply")
            raise RuntimeError(f"every model call failed. First error: {first}")

    _store_results(session, analysis, matches.links, findings)
    analysis.llm = llm_block
    analysis.status = "completed"
    analysis.seconds = round(time.perf_counter() - started, 4)
    analysis.finished_at = datetime.now(UTC)
    session.commit()


def _fail(session: Session, analysis: m.AnalysisRow, exc: Exception) -> None:
    session.rollback()
    analysis.status = "failed"
    analysis.error = f"{type(exc).__name__}: {exc}"
    analysis.finished_at = datetime.now(UTC)
    session.commit()


def start_analysis(
    session: Session,
    import_run: m.ImportRunRow,
    pipeline: str,
    *,
    client: LLMClient | None = None,
    background: bool | None = None,
) -> m.AnalysisRow:
    """Analyse an import. Rules run at once; model pipelines run in the background.

    A failure is recorded on the analysis and shown to the reviewer. It is
    never reported as a clean result.
    """
    if pipeline not in PIPELINES:
        raise ValueError(f"unknown pipeline {pipeline!r}; available: {', '.join(PIPELINES)}")
    if import_run.status == "failed":
        raise ValueError("this import failed and cannot be analysed")
    llm_config = get_llm_config(session)
    analysis = m.AnalysisRow(
        import_id=import_run.id,
        pipeline=pipeline,
        status="running",
        started_at=datetime.now(UTC),
        config=get_detection_config(session).model_dump(mode="json"),
    )
    session.add(analysis)
    session.commit()

    if background is None:
        background = pipeline != "rules"
    if not background:
        try:
            _run_pipeline(session, analysis, llm_config, client)
        except Exception as exc:  # noqa: BLE001 - recorded, then shown to the user
            _fail(session, analysis, exc)
        return analysis

    analysis_id = analysis.id

    def work() -> None:
        with session_factory()() as own:
            row = own.get(m.AnalysisRow, analysis_id)
            try:
                _run_pipeline(own, row, llm_config, client)
            except Exception as exc:  # noqa: BLE001
                _fail(own, row, exc)

    threading.Thread(target=work, name=f"analysis-{analysis_id}", daemon=True).start()
    return analysis


def mark_interrupted(session: Session) -> None:
    """On startup, anything still marked running was cut off by a restart."""
    for row_class in (m.AnalysisRow, m.ExperimentRunRow):
        for row in session.scalars(select(row_class).where(row_class.status == "running")):
            row.status = "failed"
            row.error = "Interrupted: the server stopped before this run finished."
    session.commit()
