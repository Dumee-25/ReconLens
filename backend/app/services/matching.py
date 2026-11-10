"""Record matching: invoices to purchase orders, and invoice lines to PO lines.

Every match records how it was made and how confident it is. A fuzzy match is
a lead for a reviewer, not an established fact, and downstream findings carry
the link method so that nobody mistakes one for the other.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.schemas.findings import DetectionConfig, RecordLink
from app.schemas.records import Dataset, Invoice, InvoiceLine, POLine
from app.services.normalize import description_similarity, normalize_identifier

EXACT_ID = "exact_id"
NORMALIZED_ID = "normalized_id"
FUZZY_LINES = "fuzzy_lines"


@dataclass
class LineMatch:
    invoice_line: InvoiceLine
    po_line: POLine | None
    method: str | None = None
    confidence: float = 0.0


@dataclass
class InvoiceMatch:
    invoice_id: str
    po_id: str | None = None
    po_method: str | None = None
    po_confidence: float = 0.0
    line_matches: list[LineMatch] = field(default_factory=list)

    @property
    def is_certain(self) -> bool:
        return self.po_method in (EXACT_ID, NORMALIZED_ID)


@dataclass
class MatchResult:
    invoices: dict[str, InvoiceMatch]
    links: list[RecordLink]


def match_lines(
    invoice_lines: list[InvoiceLine], po_lines: list[POLine], threshold: float
) -> list[LineMatch]:
    """Pair invoice lines with PO lines: by SKU first, then by description.

    Each PO line is used at most once.
    """
    matches: dict[int, LineMatch] = {}
    used: set[int] = set()

    for i, inv_line in enumerate(invoice_lines):
        sku = normalize_identifier(inv_line.sku)
        if not sku:
            continue
        for j, po_line in enumerate(po_lines):
            if j not in used and normalize_identifier(po_line.sku) == sku:
                matches[i] = LineMatch(inv_line, po_line, "sku", 1.0)
                used.add(j)
                break

    scored: list[tuple[float, int, int]] = []
    for i, inv_line in enumerate(invoice_lines):
        if i in matches:
            continue
        for j, po_line in enumerate(po_lines):
            if j in used:
                continue
            score = description_similarity(inv_line.description, po_line.description)
            if score >= threshold:
                scored.append((score, i, j))
    for score, i, j in sorted(scored, key=lambda item: (-item[0], item[1], item[2])):
        if i in matches or j in used:
            continue
        matches[i] = LineMatch(invoice_lines[i], po_lines[j], "description", min(score, 0.95))
        used.add(j)

    return [matches.get(i, LineMatch(line, None)) for i, line in enumerate(invoice_lines)]


def _po_candidate_score(
    invoice_lines: list[InvoiceLine], po_lines: list[POLine], threshold: float
) -> tuple[float, float]:
    """Return (coverage, mean line confidence) for an invoice against a PO.

    Coverage is the share of lines that pair up with an equal quantity.
    """
    if not invoice_lines or not po_lines:
        return 0.0, 0.0
    paired = [
        m
        for m in match_lines(invoice_lines, po_lines, threshold)
        if m.po_line is not None and m.po_line.quantity == m.invoice_line.quantity
    ]
    if not paired:
        return 0.0, 0.0
    coverage = len(paired) / max(len(invoice_lines), len(po_lines))
    return coverage, sum(m.confidence for m in paired) / len(paired)


def _find_fuzzy_po(
    invoice: Invoice, data: Dataset, claimed: set[str], config: DetectionConfig
) -> tuple[str, float] | None:
    """Find the single unclaimed PO whose lines this invoice reproduces."""
    lines = data.invoice_lines.get(invoice.invoice_id, [])
    best: list[tuple[str, float]] = []
    for po in data.purchase_orders.values():
        if (
            po.po_id in claimed
            or po.vendor_id != invoice.vendor_id
            or po.currency != invoice.currency
            or po.order_date > invoice.invoice_date
        ):
            continue
        coverage, confidence = _po_candidate_score(
            lines, data.po_lines.get(po.po_id, []), config.description_match_threshold
        )
        if coverage >= config.fuzzy_po_min_score:
            best.append((po.po_id, confidence))
    if len(best) != 1:
        # No candidate, or several equally plausible ones: do not guess.
        return None
    po_id, confidence = best[0]
    return po_id, round(0.5 + 0.3 * confidence, 2)


def match_records(data: Dataset, config: DetectionConfig | None = None) -> MatchResult:
    config = config or DetectionConfig()
    matches = {invoice_id: InvoiceMatch(invoice_id) for invoice_id in data.invoices}

    by_normalized: dict[str, list[str]] = {}
    for po_id in data.purchase_orders:
        by_normalized.setdefault(normalize_identifier(po_id), []).append(po_id)

    # Pass 1: links supported by the PO reference written on the invoice.
    claimed: set[str] = set()
    for invoice in data.invoices.values():
        match = matches[invoice.invoice_id]
        if not invoice.po_id:
            continue
        if invoice.po_id in data.purchase_orders:
            match.po_id, match.po_method, match.po_confidence = invoice.po_id, EXACT_ID, 1.0
        else:
            candidates = by_normalized.get(normalize_identifier(invoice.po_id), [])
            if len(candidates) == 1:
                match.po_id, match.po_method, match.po_confidence = (
                    candidates[0], NORMALIZED_ID, 0.95,
                )
        if match.po_id:
            claimed.add(match.po_id)

    # Pass 2: invoices with no usable reference. Oldest first, so the result
    # does not depend on file order.
    unresolved = sorted(
        (inv for inv in data.invoices.values() if matches[inv.invoice_id].po_id is None),
        key=lambda inv: (inv.invoice_date, inv.invoice_id),
    )
    for invoice in unresolved:
        found = _find_fuzzy_po(invoice, data, claimed, config)
        if found:
            match = matches[invoice.invoice_id]
            match.po_id, match.po_confidence = found
            match.po_method = FUZZY_LINES
            claimed.add(match.po_id)

    links: list[RecordLink] = []
    for invoice_id, match in matches.items():
        invoice_lines = data.invoice_lines.get(invoice_id, [])
        if match.po_id is None:
            match.line_matches = [LineMatch(line, None) for line in invoice_lines]
            continue
        links.append(
            RecordLink(
                source_type="invoice", source_id=invoice_id,
                target_type="purchase_order", target_id=match.po_id,
                method=match.po_method or "", confidence=match.po_confidence,
            )
        )
        match.line_matches = match_lines(
            invoice_lines, data.po_lines.get(match.po_id, []), config.description_match_threshold
        )
        for line_match in match.line_matches:
            if line_match.po_line is None:
                continue
            links.append(
                RecordLink(
                    source_type="invoice_line",
                    source_id=f"{invoice_id}#{line_match.invoice_line.line_no}",
                    target_type="po_line",
                    target_id=f"{match.po_id}#{line_match.po_line.line_no}",
                    method=line_match.method or "",
                    confidence=round(line_match.confidence * match.po_confidence, 2),
                )
            )

    for receipt in data.goods_receipts.values():
        links.append(
            RecordLink(
                source_type="goods_receipt", source_id=receipt.receipt_id,
                target_type="purchase_order", target_id=receipt.po_id,
                method=EXACT_ID, confidence=1.0,
            )
        )
    for invoice_id, payments in data.payments.items():
        for payment in payments:
            links.append(
                RecordLink(
                    source_type="payment", source_id=payment.payment_id,
                    target_type="invoice", target_id=invoice_id,
                    method=EXACT_ID, confidence=1.0,
                )
            )
    return MatchResult(invoices=matches, links=links)
