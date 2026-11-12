"""Tables.

Money is stored as integer minor units, never floating point. Quantities are
stored as decimal strings so they come back exactly as imported. Every source
record belongs to one import, and ``seq`` keeps the order the rows were read
in so a dataset loaded back from the database analyses the same way.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import JSON, BigInteger, ForeignKey, Index, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


def _import_fk() -> Mapped[int]:
    return mapped_column(ForeignKey("import_runs.id", ondelete="CASCADE"), index=True)


class ImportRunRow(Base):
    __tablename__ = "import_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(String(40))
    source: Mapped[str] = mapped_column(Text)
    checksum: Mapped[str] = mapped_column(String(64), unique=True)
    imported_at: Mapped[datetime]
    status: Mapped[str] = mapped_column(String(32))
    record_counts: Mapped[dict] = mapped_column(JSON)
    issues: Mapped[list] = mapped_column(JSON)
    is_demo: Mapped[bool] = mapped_column(default=False)


class VendorRow(Base):
    __tablename__ = "vendors"

    seq: Mapped[int] = mapped_column(primary_key=True)
    import_id: Mapped[int] = _import_fk()
    vendor_id: Mapped[str] = mapped_column(String(64))
    name: Mapped[str] = mapped_column(Text)


class PurchaseOrderRow(Base):
    __tablename__ = "purchase_orders"

    seq: Mapped[int] = mapped_column(primary_key=True)
    import_id: Mapped[int] = _import_fk()
    po_id: Mapped[str] = mapped_column(String(64))
    vendor_id: Mapped[str] = mapped_column(String(64))
    vendor_name: Mapped[str] = mapped_column(Text)
    order_date: Mapped[date]
    currency: Mapped[str] = mapped_column(String(3))


class POLineRow(Base):
    __tablename__ = "po_lines"

    seq: Mapped[int] = mapped_column(primary_key=True)
    import_id: Mapped[int] = _import_fk()
    po_id: Mapped[str] = mapped_column(String(64))
    line_no: Mapped[int]
    sku: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    quantity: Mapped[str] = mapped_column(String(40))
    unit_price_minor: Mapped[int] = mapped_column(BigInteger)


class POAmendmentRow(Base):
    __tablename__ = "po_amendments"

    seq: Mapped[int] = mapped_column(primary_key=True)
    import_id: Mapped[int] = _import_fk()
    amendment_id: Mapped[str] = mapped_column(String(64))
    po_id: Mapped[str] = mapped_column(String(64))
    line_no: Mapped[int]
    new_unit_price_minor: Mapped[int] = mapped_column(BigInteger)
    effective_date: Mapped[date]
    reference: Mapped[str] = mapped_column(Text)


class GoodsReceiptRow(Base):
    __tablename__ = "goods_receipts"

    seq: Mapped[int] = mapped_column(primary_key=True)
    import_id: Mapped[int] = _import_fk()
    receipt_id: Mapped[str] = mapped_column(String(64))
    po_id: Mapped[str] = mapped_column(String(64))
    receipt_date: Mapped[date]


class ReceiptLineRow(Base):
    __tablename__ = "receipt_lines"

    seq: Mapped[int] = mapped_column(primary_key=True)
    import_id: Mapped[int] = _import_fk()
    receipt_id: Mapped[str] = mapped_column(String(64))
    po_line_no: Mapped[int]
    sku: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    quantity_received: Mapped[str] = mapped_column(String(40))


class InvoiceRow(Base):
    __tablename__ = "invoices"

    seq: Mapped[int] = mapped_column(primary_key=True)
    import_id: Mapped[int] = _import_fk()
    invoice_id: Mapped[str] = mapped_column(String(64))
    invoice_number: Mapped[str] = mapped_column(Text)
    vendor_id: Mapped[str] = mapped_column(String(64))
    vendor_name: Mapped[str] = mapped_column(Text)
    po_id: Mapped[str] = mapped_column(String(64))
    invoice_date: Mapped[date]
    currency: Mapped[str] = mapped_column(String(3))
    subtotal_minor: Mapped[int] = mapped_column(BigInteger)
    tax_minor: Mapped[int] = mapped_column(BigInteger)
    total_minor: Mapped[int] = mapped_column(BigInteger)
    notes: Mapped[str] = mapped_column(Text)

    __table_args__ = (Index("ix_invoices_import_invoice", "import_id", "invoice_id"),)


class InvoiceLineRow(Base):
    __tablename__ = "invoice_lines"

    seq: Mapped[int] = mapped_column(primary_key=True)
    import_id: Mapped[int] = _import_fk()
    invoice_id: Mapped[str] = mapped_column(String(64))
    line_no: Mapped[int]
    sku: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text)
    quantity: Mapped[str] = mapped_column(String(40))
    unit_price_minor: Mapped[int] = mapped_column(BigInteger)
    line_total_minor: Mapped[int] = mapped_column(BigInteger)


class PaymentRow(Base):
    __tablename__ = "payments"

    seq: Mapped[int] = mapped_column(primary_key=True)
    import_id: Mapped[int] = _import_fk()
    payment_id: Mapped[str] = mapped_column(String(64))
    invoice_id: Mapped[str] = mapped_column(String(64))
    payment_date: Mapped[date]
    currency: Mapped[str] = mapped_column(String(3))
    amount_minor: Mapped[int] = mapped_column(BigInteger)


class AnalysisRow(Base):
    """One run of one pipeline over one import."""

    __tablename__ = "analyses"

    id: Mapped[int] = mapped_column(primary_key=True)
    import_id: Mapped[int] = _import_fk()
    pipeline: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))  # running | completed | failed
    started_at: Mapped[datetime]
    finished_at: Mapped[datetime | None]
    seconds: Mapped[float | None]
    progress_done: Mapped[int] = mapped_column(default=0)
    progress_total: Mapped[int] = mapped_column(default=0)
    error: Mapped[str | None] = mapped_column(Text)
    config: Mapped[dict] = mapped_column(JSON)
    # Model, settings, prompt fingerprint, token counts, failed invoices.
    llm: Mapped[dict | None] = mapped_column(JSON)
    cost_usd: Mapped[float] = mapped_column(default=0.0)

    import_run: Mapped[ImportRunRow] = relationship()


class RecordLinkRow(Base):
    __tablename__ = "record_links"

    id: Mapped[int] = mapped_column(primary_key=True)
    analysis_id: Mapped[int] = mapped_column(
        ForeignKey("analyses.id", ondelete="CASCADE"), index=True
    )
    source_type: Mapped[str] = mapped_column(String(32))
    source_id: Mapped[str] = mapped_column(String(80))
    target_type: Mapped[str] = mapped_column(String(32))
    target_id: Mapped[str] = mapped_column(String(80))
    method: Mapped[str] = mapped_column(String(32))
    confidence: Mapped[float]


class FindingRow(Base):
    __tablename__ = "findings"

    id: Mapped[int] = mapped_column(primary_key=True)
    analysis_id: Mapped[int] = mapped_column(
        ForeignKey("analyses.id", ondelete="CASCADE"), index=True
    )
    finding_id: Mapped[str] = mapped_column(String(32))
    type: Mapped[str] = mapped_column(String(32))
    severity: Mapped[str] = mapped_column(String(8))
    invoice_id: Mapped[str] = mapped_column(String(64))
    vendor_id: Mapped[str] = mapped_column(String(64))
    related_record_ids: Mapped[list] = mapped_column(JSON)
    amount_minor: Mapped[int | None] = mapped_column(BigInteger)
    currency: Mapped[str | None] = mapped_column(String(3))
    evidence: Mapped[list] = mapped_column(JSON)
    explanation: Mapped[str] = mapped_column(Text)
    detection_method: Mapped[str] = mapped_column(String(16))
    pipeline: Mapped[str] = mapped_column(String(16))
    link_method: Mapped[str | None] = mapped_column(String(32))
    link_confidence: Mapped[float | None]
    status: Mapped[str] = mapped_column(String(24), default="open")

    reviews: Mapped[list[ReviewActionRow]] = relationship(
        back_populates="finding", order_by="ReviewActionRow.id", cascade="all, delete-orphan"
    )


class ReviewActionRow(Base):
    """A reviewer's decision. Rows are only ever added, so the history is complete."""

    __tablename__ = "review_actions"

    id: Mapped[int] = mapped_column(primary_key=True)
    finding_pk: Mapped[int] = mapped_column(
        ForeignKey("findings.id", ondelete="CASCADE"), index=True
    )
    decision: Mapped[str] = mapped_column(String(24))
    previous_status: Mapped[str] = mapped_column(String(24))
    reviewer: Mapped[str] = mapped_column(String(80))
    note: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime]

    finding: Mapped[FindingRow] = relationship(back_populates="reviews")


class SettingRow(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)


class ExperimentRunRow(Base):
    """An index of a saved experiment run. The run's files remain the record."""

    __tablename__ = "experiment_runs"

    run_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    pipeline: Mapped[str] = mapped_column(String(16))
    model: Mapped[str | None] = mapped_column(String(80))
    llm_seed: Mapped[int | None]
    status: Mapped[str] = mapped_column(String(16))  # running | completed | failed
    origin: Mapped[str] = mapped_column(String(16))  # published | local
    held_out_split: Mapped[bool] = mapped_column(default=False)
    dataset_path: Mapped[str] = mapped_column(Text)
    dataset_checksum: Mapped[str] = mapped_column(String(64))
    generator: Mapped[dict | None] = mapped_column(JSON)
    started_at: Mapped[datetime]
    seconds: Mapped[float | None]
    cost_usd: Mapped[float] = mapped_column(default=0.0)
    progress_done: Mapped[int] = mapped_column(default=0)
    progress_total: Mapped[int] = mapped_column(default=0)
    error: Mapped[str | None] = mapped_column(Text)
    run_metadata: Mapped[dict] = mapped_column(JSON)
    metrics: Mapped[dict | None] = mapped_column(JSON)


class ExperimentPredictionRow(Base):
    """The scorer's decision for one invoice in one experiment run."""

    __tablename__ = "experiment_predictions"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(
        ForeignKey("experiment_runs.run_id", ondelete="CASCADE"), index=True
    )
    invoice_id: Mapped[str] = mapped_column(String(64))
    scenario: Mapped[str] = mapped_column(String(64))
    expected: Mapped[str] = mapped_column(String(32))
    predicted: Mapped[list] = mapped_column(JSON)
    outcome: Mapped[str] = mapped_column(String(24))
    extra_types: Mapped[list] = mapped_column(JSON)
    amount_expected_minor: Mapped[int | None] = mapped_column(BigInteger)
    amount_predicted_minor: Mapped[int | None] = mapped_column(BigInteger)
    amount_exact: Mapped[bool | None]
    # The findings the pipeline raised on this invoice, with their evidence.
    findings: Mapped[list] = mapped_column(JSON)
