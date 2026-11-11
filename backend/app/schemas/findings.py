"""Findings, record links, import runs and detection settings."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class FindingType(StrEnum):
    DUPLICATE_INVOICE = "duplicate_invoice"
    NEAR_DUPLICATE = "near_duplicate"
    PRICE_MISMATCH = "price_mismatch"
    QUANTITY_MISMATCH = "quantity_mismatch"
    PAYMENT_MISMATCH = "payment_mismatch"
    MISSING_PO = "missing_po"
    TOTAL_INCONSISTENCY = "total_inconsistency"
    SUPPLIER_INCONSISTENCY = "supplier_inconsistency"


class Severity(StrEnum):
    """Review priority. This is not a fraud probability."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class FindingStatus(StrEnum):
    OPEN = "open"
    CONFIRMED = "confirmed"
    DISMISSED = "dismissed"
    NEEDS_INVESTIGATION = "needs_investigation"


class EvidenceField(BaseModel):
    """One exact field of one source record that a finding relies on."""

    record_type: str
    record_id: str
    field: str
    value: str


class Finding(BaseModel):
    finding_id: str
    type: FindingType
    severity: Severity
    invoice_id: str
    vendor_id: str
    related_record_ids: list[str] = Field(default_factory=list)
    amount_minor: int | None = None
    currency: str | None = None
    evidence: list[EvidenceField]
    explanation: str
    detection_method: str = "rule"
    pipeline: str = "rules"
    link_method: str | None = None
    link_confidence: float | None = None
    status: FindingStatus = FindingStatus.OPEN


class RecordLink(BaseModel):
    """A match between two records, with how it was made and how sure it is."""

    source_type: str
    source_id: str
    target_type: str
    target_id: str
    method: str
    confidence: float = Field(ge=0, le=1)


class ImportIssue(BaseModel):
    file: str
    row: int | None = None
    message: str


class ImportRun(BaseModel):
    run_id: str
    source: str
    checksum: str
    imported_at: datetime
    status: str
    record_counts: dict[str, int]
    issue_count: int


class DetectionConfig(BaseModel):
    """Thresholds for matching and the rules detector."""

    price_tolerance_minor: int = 0
    payment_tolerance_minor: int = 0
    near_duplicate_window_days: int = 60
    # Resubmissions often differ by a few cents of tax or rounding.
    near_duplicate_total_tolerance_pct: float = 1.0
    vendor_alias_similarity_threshold: float = 0.9
    # When a model names the PO for an invoice with no usable reference, code
    # accepts it only if quantities match and prices are within this band.
    po_verification_price_band_pct: float = 25.0
    description_match_threshold: float = 0.6
    vendor_similarity_threshold: float = 0.8
    fuzzy_po_min_score: float = 0.99
    severity_high_minor: int = 100_000
    severity_medium_minor: int = 10_000
