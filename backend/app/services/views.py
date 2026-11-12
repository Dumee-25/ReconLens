"""Read models for the UI: summaries, transaction lists and source documents.

Documents are laid out with the same record types, record ids and field names
that findings cite as evidence, so the UI can point at the exact cell a
finding relies on.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import models as m
from app.experiments.grounding import FIELDS
from app.services.money import format_money

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}
NOTICE = (
    "A flag is a mismatch that needs review. It is not a finding of fraud, and flagged"
    " exposure is not confirmed loss."
)


def iso(value: datetime | None) -> str | None:
    """Timestamps are stored in UTC; say so, since SQLite drops the offset."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.isoformat()


def money(minor: int | None, currency: str | None) -> str | None:
    if minor is None or not currency:
        return None
    return format_money(minor, currency)


def _cells(record_type: str, row, currency: str | None) -> dict[str, str]:
    cells = {}
    for field, (attribute, is_money) in FIELDS[record_type].items():
        value = getattr(row, attribute)
        if is_money:
            cells[field] = format_money(value, currency) if currency else str(value)
        else:
            cells[field] = "" if value is None else str(value)
    return cells


def _fields(record_type: str, record_id: str, row, currency: str | None) -> list[dict]:
    return [
        {"record_type": record_type, "record_id": record_id, "field": field, "value": value}
        for field, value in _cells(record_type, row, currency).items()
    ]


def _rows(session: Session, row_class, import_id: int, **where):
    query = select(row_class).where(row_class.import_id == import_id)
    for column, value in where.items():
        query = query.where(getattr(row_class, column) == value)
    return list(session.scalars(query.order_by(row_class.seq)))


def invoice_document(session: Session, import_id: int, invoice_id: str) -> dict | None:
    invoices = _rows(session, m.InvoiceRow, import_id, invoice_id=invoice_id)
    if not invoices:
        return None
    invoice = invoices[0]
    lines = _rows(session, m.InvoiceLineRow, import_id, invoice_id=invoice_id)
    return {
        "kind": "invoice",
        "id": invoice_id,
        "title": f"Invoice {invoice.invoice_number}",
        "fields": _fields("invoice", invoice_id, invoice, invoice.currency),
        "tables": [
            {
                "title": "Lines",
                "record_type": "invoice_line",
                "columns": list(FIELDS["invoice_line"]),
                "rows": [
                    {
                        "record_id": f"{invoice_id}#{line.line_no}",
                        "label": str(line.line_no),
                        "cells": _cells("invoice_line", line, invoice.currency),
                    }
                    for line in lines
                ],
            }
        ],
    }


def po_document(session: Session, import_id: int, po_id: str) -> dict | None:
    orders = _rows(session, m.PurchaseOrderRow, import_id, po_id=po_id)
    if not orders:
        return None
    order = orders[0]
    tables = [
        {
            "title": "Lines",
            "record_type": "po_line",
            "columns": list(FIELDS["po_line"]),
            "rows": [
                {
                    "record_id": f"{po_id}#{line.line_no}",
                    "label": str(line.line_no),
                    "cells": _cells("po_line", line, order.currency),
                }
                for line in _rows(session, m.POLineRow, import_id, po_id=po_id)
            ],
        }
    ]
    amendments = _rows(session, m.POAmendmentRow, import_id, po_id=po_id)
    if amendments:
        tables.append(
            {
                "title": "Approved price amendments",
                "record_type": "po_amendment",
                "columns": list(FIELDS["po_amendment"]),
                "rows": [
                    {
                        "record_id": a.amendment_id,
                        "label": a.amendment_id,
                        "cells": _cells("po_amendment", a, order.currency),
                    }
                    for a in amendments
                ],
            }
        )
    return {
        "kind": "purchase_order",
        "id": po_id,
        "title": f"Purchase order {po_id}",
        "fields": _fields("purchase_order", po_id, order, order.currency),
        "tables": tables,
    }


def receipt_documents(session: Session, import_id: int, po_id: str) -> list[dict]:
    documents = []
    for receipt in _rows(session, m.GoodsReceiptRow, import_id, po_id=po_id):
        lines = _rows(session, m.ReceiptLineRow, import_id, receipt_id=receipt.receipt_id)
        documents.append(
            {
                "kind": "goods_receipt",
                "id": receipt.receipt_id,
                "title": f"Goods receipt {receipt.receipt_id}",
                "fields": _fields("goods_receipt", receipt.receipt_id, receipt, None),
                "tables": [
                    {
                        "title": "Lines received",
                        "record_type": "receipt_line",
                        "columns": list(FIELDS["receipt_line"]),
                        "rows": [
                            {
                                "record_id": f"{receipt.receipt_id}#{line.po_line_no}",
                                "label": str(line.po_line_no),
                                "cells": _cells("receipt_line", line, None),
                            }
                            for line in lines
                        ],
                    }
                ],
            }
        )
    return documents


def payments_document(session: Session, import_id: int, invoice_id: str) -> dict | None:
    payments = _rows(session, m.PaymentRow, import_id, invoice_id=invoice_id)
    if not payments:
        return None
    return {
        "kind": "payments",
        "id": invoice_id,
        "title": "Payments",
        "fields": [],
        "tables": [
            {
                "title": "Payments against this invoice",
                "record_type": "payment",
                "columns": list(FIELDS["payment"]),
                "rows": [
                    {
                        "record_id": p.payment_id,
                        "label": p.payment_id,
                        "cells": _cells("payment", p, p.currency),
                    }
                    for p in payments
                ],
            }
        ],
    }


def vendor_document(session: Session, import_id: int, vendor_id: str) -> dict | None:
    vendors = _rows(session, m.VendorRow, import_id, vendor_id=vendor_id)
    if not vendors:
        return None
    return {
        "kind": "vendor",
        "id": vendor_id,
        "title": f"Vendor record {vendor_id}",
        "fields": [
            {"record_type": "vendor", "record_id": vendor_id, "field": "name",
             "value": vendors[0].name}
        ],
        "tables": [],
    }


def invoice_link(session: Session, analysis_id: int, invoice_id: str) -> dict | None:
    link = session.scalar(
        select(m.RecordLinkRow).where(
            m.RecordLinkRow.analysis_id == analysis_id,
            m.RecordLinkRow.source_type == "invoice",
            m.RecordLinkRow.source_id == invoice_id,
        )
    )
    if link is None:
        return None
    return {
        "target_type": link.target_type,
        "target_id": link.target_id,
        "method": link.method,
        "confidence": link.confidence,
        "certain": link.method in ("exact_id", "normalized_id"),
    }


def documents_for(
    session: Session,
    analysis: m.AnalysisRow,
    invoice_id: str,
    extra_record_ids: list[str] | None = None,
) -> list[dict]:
    """The invoice and everything it is compared against, in reading order."""
    import_id = analysis.import_id
    documents: list[dict] = []
    seen: set[tuple[str, str]] = set()

    def add(document: dict | None) -> None:
        if document and (document["kind"], document["id"]) not in seen:
            seen.add((document["kind"], document["id"]))
            documents.append(document)

    def add_po(po_id: str) -> None:
        add(po_document(session, import_id, po_id))
        for receipt in receipt_documents(session, import_id, po_id):
            add(receipt)

    invoice = invoice_document(session, import_id, invoice_id)
    add(invoice)
    link = invoice_link(session, analysis.id, invoice_id)
    if link:
        add_po(link["target_id"])
    add(payments_document(session, import_id, invoice_id))
    for record_id in extra_record_ids or []:
        base = record_id.split("#", 1)[0]
        other = invoice_document(session, import_id, base)
        if other:
            add(other)
            add(payments_document(session, import_id, base))
            continue
        if po_document(session, import_id, base):
            add_po(base)
            continue
        add(vendor_document(session, import_id, base))
    if invoice:
        vendor_id = next(f["value"] for f in invoice["fields"] if f["field"] == "vendor_id")
        add(vendor_document(session, import_id, vendor_id))
    return documents


def finding_json(row: m.FindingRow, vendor_names: dict[str, str] | None = None) -> dict:
    return {
        "id": row.id,
        "finding_id": row.finding_id,
        "analysis_id": row.analysis_id,
        "type": row.type,
        "severity": row.severity,
        "invoice_id": row.invoice_id,
        "vendor_id": row.vendor_id,
        "vendor_name": (vendor_names or {}).get(row.vendor_id),
        "related_record_ids": row.related_record_ids,
        "amount_minor": row.amount_minor,
        "currency": row.currency,
        "amount_display": money(row.amount_minor, row.currency),
        "evidence": row.evidence,
        "explanation": row.explanation,
        "detection_method": row.detection_method,
        "pipeline": row.pipeline,
        "link_method": row.link_method,
        "link_confidence": row.link_confidence,
        "status": row.status,
    }


def review_json(row: m.ReviewActionRow) -> dict:
    return {
        "id": row.id,
        "decision": row.decision,
        "previous_status": row.previous_status,
        "reviewer": row.reviewer,
        "note": row.note,
        "created_at": iso(row.created_at),
    }


def vendor_names(session: Session, import_id: int) -> dict[str, str]:
    return {v.vendor_id: v.name for v in _rows(session, m.VendorRow, import_id)}


def import_json(row: m.ImportRunRow) -> dict:
    return {
        "id": row.id,
        "run_id": row.run_id,
        "source": row.source,
        "checksum": row.checksum,
        "imported_at": iso(row.imported_at),
        "status": row.status,
        "record_counts": row.record_counts,
        "issue_count": len(row.issues),
        "is_demo": row.is_demo,
    }


def analysis_json(row: m.AnalysisRow, finding_count: int | None = None) -> dict:
    llm = row.llm or {}
    return {
        "id": row.id,
        "import_id": row.import_id,
        "import": import_json(row.import_run),
        "pipeline": row.pipeline,
        "status": row.status,
        "started_at": iso(row.started_at),
        "finished_at": iso(row.finished_at),
        "seconds": row.seconds,
        "progress_done": row.progress_done,
        "progress_total": row.progress_total,
        "error": row.error,
        "config": row.config,
        "cost_usd": row.cost_usd,
        "model": llm.get("model"),
        "model_calls": llm.get("model_calls"),
        "input_tokens": llm.get("input_tokens"),
        "output_tokens": llm.get("output_tokens"),
        "failed_invoice_ids": llm.get("failed_invoice_ids", []),
        "skipped_invoice_ids": llm.get("skipped_invoice_ids", []),
        "finding_count": finding_count,
    }


def overview(session: Session, analysis: m.AnalysisRow) -> dict:
    findings = list(
        session.scalars(select(m.FindingRow).where(m.FindingRow.analysis_id == analysis.id))
    )
    names = vendor_names(session, analysis.import_id)
    invoices = _rows(session, m.InvoiceRow, analysis.import_id)
    invoice_dates = {i.invoice_id: i.invoice_date for i in invoices}

    def exposure(rows) -> dict[str, dict]:
        totals: Counter[str] = Counter()
        for f in rows:
            if f.amount_minor is not None and f.currency:
                # Kept per currency: amounts in different currencies are never added.
                totals[f.currency] += f.amount_minor
        return {
            currency: {"minor": minor, "display": format_money(minor, currency)}
            for currency, minor in sorted(totals.items())
        }

    by_type: dict[str, list] = defaultdict(list)
    by_vendor: dict[str, list] = defaultdict(list)
    by_month: dict[str, list] = defaultdict(list)
    for f in findings:
        by_type[f.type].append(f)
        by_vendor[f.vendor_id].append(f)
        when = invoice_dates.get(f.invoice_id)
        if when:
            by_month[when.strftime("%Y-%m")].append(f)
    invoices_by_month = Counter(i.invoice_date.strftime("%Y-%m") for i in invoices)
    flagged = {f.invoice_id for f in findings}
    status = Counter(f.status for f in findings)
    recent = sorted(
        findings, key=lambda f: (SEVERITY_ORDER.get(f.severity, 9), -(f.amount_minor or 0))
    )[:8]

    def group(rows) -> dict:
        return {
            "findings": len(rows),
            "invoices": len({f.invoice_id for f in rows}),
            "exposure": exposure(rows),
        }

    return {
        "notice": NOTICE,
        "analysis": analysis_json(analysis, len(findings)),
        "record_counts": analysis.import_run.record_counts,
        "invoices": len(invoices),
        "flagged_invoices": len(flagged),
        "findings": len(findings),
        "exposure": exposure(findings),
        "confirmed_exposure": exposure([f for f in findings if f.status == "confirmed"]),
        "by_status": {
            key: status.get(key, 0)
            for key in ("open", "confirmed", "dismissed", "needs_investigation")
        },
        "by_severity": {
            key: sum(1 for f in findings if f.severity == key) for key in SEVERITY_ORDER
        },
        "by_type": [
            {"type": key, **group(rows)}
            for key, rows in sorted(by_type.items(), key=lambda item: -len(item[1]))
        ],
        "by_vendor": [
            {"vendor_id": key, "vendor_name": names.get(key), **group(rows)}
            for key, rows in sorted(by_vendor.items(), key=lambda item: -len(item[1]))[:10]
        ],
        "by_method": dict(Counter(f.detection_method for f in findings)),
        "by_month": [
            {
                "month": month,
                "invoices": invoices_by_month[month],
                "flagged_invoices": len({f.invoice_id for f in by_month.get(month, [])}),
                "findings": len(by_month.get(month, [])),
                "exposure": exposure(by_month.get(month, [])),
            }
            for month in sorted(invoices_by_month)
        ],
        "top_findings": [finding_json(f, names) for f in recent],
    }


def transactions(session: Session, analysis: m.AnalysisRow) -> list[dict]:
    import_id = analysis.import_id
    names = vendor_names(session, import_id)
    links = {
        link.source_id: link
        for link in session.scalars(
            select(m.RecordLinkRow).where(
                m.RecordLinkRow.analysis_id == analysis.id,
                m.RecordLinkRow.source_type == "invoice",
            )
        )
    }
    paid: Counter[str] = Counter()
    for payment in _rows(session, m.PaymentRow, import_id):
        paid[payment.invoice_id] += payment.amount_minor
    flags: dict[str, list[m.FindingRow]] = defaultdict(list)
    for finding in session.scalars(
        select(m.FindingRow).where(m.FindingRow.analysis_id == analysis.id)
    ):
        flags[finding.invoice_id].append(finding)

    rows = []
    for invoice in _rows(session, m.InvoiceRow, import_id):
        link = links.get(invoice.invoice_id)
        found = flags.get(invoice.invoice_id, [])
        severities = sorted((f.severity for f in found), key=lambda s: SEVERITY_ORDER.get(s, 9))
        rows.append(
            {
                "invoice_id": invoice.invoice_id,
                "invoice_number": invoice.invoice_number,
                "vendor_id": invoice.vendor_id,
                "vendor_name": names.get(invoice.vendor_id) or invoice.vendor_name,
                "invoice_date": invoice.invoice_date.isoformat(),
                "currency": invoice.currency,
                "total_minor": invoice.total_minor,
                "total_display": format_money(invoice.total_minor, invoice.currency),
                "paid_minor": paid.get(invoice.invoice_id, 0),
                "paid_display": format_money(paid.get(invoice.invoice_id, 0), invoice.currency),
                "po_reference": invoice.po_id,
                "linked_po_id": link.target_id if link else None,
                "link_method": link.method if link else None,
                "link_confidence": link.confidence if link else None,
                "finding_types": sorted({f.type for f in found}),
                "finding_count": len(found),
                "top_severity": severities[0] if severities else None,
            }
        )
    return rows
