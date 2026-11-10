"""Pipeline A: deterministic rules.

Every finding cites the exact source fields it rests on, and every amount is
computed here in integer minor units. A finding is a flag for human review,
not a conclusion about intent.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from datetime import date
from decimal import Decimal

from app.schemas.findings import (
    DetectionConfig,
    EvidenceField,
    Finding,
    FindingType,
    Severity,
)
from app.schemas.records import Dataset, Invoice, InvoiceLine, POAmendment, POLine
from app.services.matching import InvoiceMatch, MatchResult
from app.services.money import extend, format_money
from app.services.normalize import (
    description_tokens,
    normalize_identifier,
    normalize_vendor_name,
    similarity,
)

_SEVERITY_ORDER = {Severity.HIGH: 0, Severity.MEDIUM: 1, Severity.LOW: 2}


def _ev(record_type: str, record_id: str, field: str, value: object) -> EvidenceField:
    return EvidenceField(record_type=record_type, record_id=record_id, field=field, value=str(value))


def _finding_id(kind: FindingType, invoice_id: str, discriminator: str = "") -> str:
    digest = hashlib.sha256(f"{kind.value}|{invoice_id}|{discriminator}".encode()).hexdigest()
    return f"F-{digest[:12]}"


def _severity(amount_minor: int | None, config: DetectionConfig, floor: Severity) -> Severity:
    by_amount = Severity.LOW
    if amount_minor is not None:
        if amount_minor >= config.severity_high_minor:
            by_amount = Severity.HIGH
        elif amount_minor >= config.severity_medium_minor:
            by_amount = Severity.MEDIUM
    return min(by_amount, floor, key=_SEVERITY_ORDER.__getitem__)


def _link_note(match: InvoiceMatch) -> str:
    if match.is_certain:
        return ""
    return (
        f" The link to {match.po_id} was inferred from matching line items"
        f" (confidence {match.po_confidence:.2f}), so confirm the PO first."
    )


def applicable_po_price(
    po_line: POLine, amendments: list[POAmendment], on_date: date
) -> tuple[int, POAmendment | None]:
    """Approved unit price for a PO line on a date, honouring amendments."""
    in_force = [
        a for a in amendments if a.line_no == po_line.line_no and a.effective_date <= on_date
    ]
    if not in_force:
        return po_line.unit_price_minor, None
    latest = max(in_force, key=lambda a: (a.effective_date, a.amendment_id))
    return latest.new_unit_price_minor, latest


class RulesDetector:
    def __init__(self, data: Dataset, matches: MatchResult, config: DetectionConfig | None = None):
        self.data = data
        self.matches = matches
        self.config = config or DetectionConfig()

    def run(self) -> list[Finding]:
        findings: list[Finding] = []
        findings += self._duplicates()
        for invoice in self.data.invoices.values():
            match = self.matches.invoices[invoice.invoice_id]
            findings += self._missing_po(invoice, match)
            findings += self._price_and_quantity(invoice, match)
            findings += self._totals(invoice)
            findings += self._payments(invoice)
            findings += self._supplier(invoice)
        findings.sort(
            key=lambda f: (_SEVERITY_ORDER[f.severity], -(f.amount_minor or 0), f.finding_id)
        )
        return findings

    # -- duplicates -------------------------------------------------------

    def _line_signature(self, invoice_id: str) -> tuple:
        lines = self.data.invoice_lines.get(invoice_id, [])
        return tuple(
            sorted(
                (
                    normalize_identifier(line.sku)
                    or " ".join(sorted(description_tokens(line.description))),
                    line.quantity,
                    line.unit_price_minor,
                )
                for line in lines
            )
        )

    def _duplicates(self) -> list[Finding]:
        groups: dict[tuple, list[Invoice]] = defaultdict(list)
        for invoice in self.data.invoices.values():
            groups[(invoice.vendor_id, invoice.currency, invoice.total_minor)].append(invoice)

        findings: list[Finding] = []
        for group in groups.values():
            if len(group) < 2:
                continue
            group.sort(key=lambda inv: (inv.invoice_date, inv.invoice_id))
            for position, later in enumerate(group[1:], start=1):
                earlier_invoices = group[:position]
                exact = next(
                    (
                        e for e in earlier_invoices
                        if e.invoice_number.casefold() == later.invoice_number.casefold()
                    ),
                    None,
                )
                if exact is not None:
                    findings.append(self._duplicate_finding(exact, later, exact=True))
                    continue
                near = next((e for e in earlier_invoices if self._is_near_duplicate(e, later)), None)
                if near is not None:
                    findings.append(self._duplicate_finding(near, later, exact=False))
        return findings

    def _is_near_duplicate(self, earlier: Invoice, later: Invoice) -> bool:
        if (later.invoice_date - earlier.invoice_date).days > self.config.near_duplicate_window_days:
            return False
        po_a = self.matches.invoices[earlier.invoice_id].po_id
        po_b = self.matches.invoices[later.invoice_id].po_id
        if po_a and po_b and po_a != po_b:
            # Two different purchase orders: repeat business, not a resubmission.
            return False
        signature = self._line_signature(earlier.invoice_id)
        return bool(signature) and signature == self._line_signature(later.invoice_id)

    def _duplicate_finding(self, earlier: Invoice, later: Invoice, *, exact: bool) -> Finding:
        kind = FindingType.DUPLICATE_INVOICE if exact else FindingType.NEAR_DUPLICATE
        evidence = []
        for inv in (earlier, later):
            evidence += [
                _ev("invoice", inv.invoice_id, "invoice_number", inv.invoice_number),
                _ev("invoice", inv.invoice_id, "vendor_id", inv.vendor_id),
                _ev("invoice", inv.invoice_id, "total", format_money(inv.total_minor, inv.currency)),
                _ev("invoice", inv.invoice_id, "invoice_date", inv.invoice_date),
            ]
        amount = format_money(later.total_minor, later.currency)
        if exact:
            explanation = (
                f"Invoice {later.invoice_id} repeats invoice number {later.invoice_number!r} from"
                f" vendor {later.vendor_id} for the same total ({amount}) as {earlier.invoice_id}."
            )
        else:
            number_similarity = similarity(
                normalize_identifier(earlier.invoice_number),
                normalize_identifier(later.invoice_number),
            )
            evidence += [
                _ev("invoice", inv.invoice_id, "po_id", inv.po_id or "(blank)")
                for inv in (earlier, later)
            ]
            explanation = (
                f"Invoice {later.invoice_id} ({later.invoice_number!r}) has the same vendor, line"
                f" items and total ({amount}) as {earlier.invoice_id}"
                f" ({earlier.invoice_number!r}), dated"
                f" {(later.invoice_date - earlier.invoice_date).days} day(s) later and not tied to"
                f" a different purchase order. Invoice number similarity: {number_similarity:.2f}."
            )
        return Finding(
            finding_id=_finding_id(kind, later.invoice_id, earlier.invoice_id),
            type=kind,
            severity=_severity(later.total_minor, self.config, Severity.MEDIUM),
            invoice_id=later.invoice_id,
            vendor_id=later.vendor_id,
            related_record_ids=[earlier.invoice_id],
            amount_minor=later.total_minor,
            currency=later.currency,
            evidence=evidence,
            explanation=explanation,
        )

    # -- missing PO -------------------------------------------------------

    def _missing_po(self, invoice: Invoice, match: InvoiceMatch) -> list[Finding]:
        if match.po_id is not None:
            return []
        if invoice.po_id:
            reason = f"references {invoice.po_id!r}, which matches no purchase order on file"
        else:
            reason = "carries no purchase order reference"
        return [
            Finding(
                finding_id=_finding_id(FindingType.MISSING_PO, invoice.invoice_id),
                type=FindingType.MISSING_PO,
                severity=_severity(invoice.total_minor, self.config, Severity.MEDIUM),
                invoice_id=invoice.invoice_id,
                vendor_id=invoice.vendor_id,
                amount_minor=invoice.total_minor,
                currency=invoice.currency,
                evidence=[
                    _ev("invoice", invoice.invoice_id, "po_id", invoice.po_id or "(blank)"),
                    _ev(
                        "invoice", invoice.invoice_id, "total",
                        format_money(invoice.total_minor, invoice.currency),
                    ),
                ],
                explanation=(
                    f"Invoice {invoice.invoice_id} {reason}, and no open purchase order from"
                    f" vendor {invoice.vendor_id} matches its line items."
                ),
            )
        ]

    # -- price and quantity ----------------------------------------------

    def _received(self, po_id: str, line_no: int) -> tuple[Decimal, list[EvidenceField]]:
        total = Decimal(0)
        evidence: list[EvidenceField] = []
        for receipt in self.data.goods_receipts.values():
            if receipt.po_id != po_id:
                continue
            for line in self.data.receipt_lines.get(receipt.receipt_id, []):
                if line.po_line_no == line_no:
                    total += line.quantity_received
                    evidence.append(
                        _ev(
                            "receipt_line", f"{receipt.receipt_id}#{line_no}",
                            "quantity_received", line.quantity_received,
                        )
                    )
        return total, evidence

    def _price_and_quantity(self, invoice: Invoice, match: InvoiceMatch) -> list[Finding]:
        if match.po_id is None:
            return []
        findings: list[Finding] = []
        amendments = self.data.po_amendments.get(match.po_id, [])
        for line_match in match.line_matches:
            po_line = line_match.po_line
            if po_line is None:
                continue
            line = line_match.invoice_line
            findings += self._price(invoice, match, line, po_line, amendments)
            findings += self._quantity(invoice, match, line, po_line)
        return findings

    def _price(
        self,
        invoice: Invoice,
        match: InvoiceMatch,
        line: InvoiceLine,
        po_line: POLine,
        amendments: list[POAmendment],
    ) -> list[Finding]:
        approved, amendment = applicable_po_price(po_line, amendments, invoice.invoice_date)
        difference = line.unit_price_minor - approved
        if abs(difference) <= self.config.price_tolerance_minor:
            return []
        cur = invoice.currency
        line_id = f"{invoice.invoice_id}#{line.line_no}"
        po_line_id = f"{po_line.po_id}#{po_line.line_no}"
        evidence = [
            _ev("invoice_line", line_id, "unit_price", format_money(line.unit_price_minor, cur)),
            _ev("invoice_line", line_id, "quantity", line.quantity),
            _ev("po_line", po_line_id, "unit_price", format_money(po_line.unit_price_minor, cur)),
        ]
        basis = f"the PO price of {format_money(approved, cur)}"
        if amendment is not None:
            evidence.append(
                _ev(
                    "po_amendment", amendment.amendment_id, "new_unit_price",
                    format_money(amendment.new_unit_price_minor, cur),
                )
            )
            basis = (
                f"the amended price of {format_money(approved, cur)}"
                f" ({amendment.amendment_id}, effective {amendment.effective_date})"
            )
        pending = [
            a for a in amendments
            if a.line_no == po_line.line_no and a.effective_date > invoice.invoice_date
        ]
        for future in pending:
            evidence.append(
                _ev("po_amendment", future.amendment_id, "effective_date", future.effective_date)
            )
        amount = extend(line.quantity, difference) if difference > 0 else None
        if amount is not None:
            impact = f"Overbilled by {format_money(amount, cur)} across {line.quantity} unit(s)."
        else:
            impact = "The invoice price is below the approved price, so no overbilling is counted."
        if pending:
            impact += (
                f" Amendment {pending[0].amendment_id} takes effect on"
                f" {pending[0].effective_date}, after the invoice date {invoice.invoice_date}."
            )
        return [
            Finding(
                finding_id=_finding_id(
                    FindingType.PRICE_MISMATCH, invoice.invoice_id, str(line.line_no)
                ),
                type=FindingType.PRICE_MISMATCH,
                severity=_severity(amount, self.config, Severity.LOW),
                invoice_id=invoice.invoice_id,
                vendor_id=invoice.vendor_id,
                related_record_ids=[po_line.po_id],
                amount_minor=amount,
                currency=cur,
                evidence=evidence,
                explanation=(
                    f"Invoice {invoice.invoice_id} line {line.line_no} bills"
                    f" {format_money(line.unit_price_minor, cur)} per unit against {basis}."
                    f" {impact}{_link_note(match)}"
                ),
                link_method=match.po_method,
                link_confidence=match.po_confidence,
            )
        ]

    def _quantity(
        self, invoice: Invoice, match: InvoiceMatch, line: InvoiceLine, po_line: POLine
    ) -> list[Finding]:
        received, receipt_evidence = self._received(po_line.po_id, po_line.line_no)
        if line.quantity <= received:
            return []
        cur = invoice.currency
        excess = line.quantity - received
        amount = extend(excess, line.unit_price_minor)
        line_id = f"{invoice.invoice_id}#{line.line_no}"
        evidence = [
            _ev("invoice_line", line_id, "quantity", line.quantity),
            _ev("invoice_line", line_id, "unit_price", format_money(line.unit_price_minor, cur)),
            _ev("po_line", f"{po_line.po_id}#{po_line.line_no}", "quantity", po_line.quantity),
            *receipt_evidence,
        ]
        receipts = sorted({e.record_id.rsplit("#", 1)[0] for e in receipt_evidence})
        seen = f"{len(receipts)} goods receipt(s)" if receipts else "no goods receipt on file"
        return [
            Finding(
                finding_id=_finding_id(
                    FindingType.QUANTITY_MISMATCH, invoice.invoice_id, str(line.line_no)
                ),
                type=FindingType.QUANTITY_MISMATCH,
                severity=_severity(amount, self.config, Severity.LOW),
                invoice_id=invoice.invoice_id,
                vendor_id=invoice.vendor_id,
                related_record_ids=[po_line.po_id, *receipts],
                amount_minor=amount,
                currency=cur,
                evidence=evidence,
                explanation=(
                    f"Invoice {invoice.invoice_id} line {line.line_no} bills {line.quantity}"
                    f" unit(s) but {received} were received against {po_line.po_id} line"
                    f" {po_line.line_no} ({seen}). The {excess} unit(s) not received are worth"
                    f" {format_money(amount, cur)} at the invoiced price.{_link_note(match)}"
                ),
                link_method=match.po_method,
                link_confidence=match.po_confidence,
            )
        ]

    # -- totals -----------------------------------------------------------

    def _totals(self, invoice: Invoice) -> list[Finding]:
        cur = invoice.currency
        lines = self.data.invoice_lines.get(invoice.invoice_id, [])
        evidence: list[EvidenceField] = []
        problems: list[str] = []
        largest = 0

        for line in lines:
            expected = extend(line.quantity, line.unit_price_minor)
            if expected != line.line_total_minor:
                line_id = f"{invoice.invoice_id}#{line.line_no}"
                evidence += [
                    _ev("invoice_line", line_id, "quantity", line.quantity),
                    _ev(
                        "invoice_line", line_id, "unit_price",
                        format_money(line.unit_price_minor, cur),
                    ),
                    _ev(
                        "invoice_line", line_id, "line_total",
                        format_money(line.line_total_minor, cur),
                    ),
                ]
                problems.append(
                    f"line {line.line_no} total is {format_money(line.line_total_minor, cur)} but"
                    f" quantity x unit price is {format_money(expected, cur)}"
                )
                largest = max(largest, abs(expected - line.line_total_minor))

        if lines:
            line_sum = sum(line.line_total_minor for line in lines)
            if line_sum != invoice.subtotal_minor:
                evidence.append(
                    _ev(
                        "invoice", invoice.invoice_id, "subtotal",
                        format_money(invoice.subtotal_minor, cur),
                    )
                )
                problems.append(
                    f"subtotal is {format_money(invoice.subtotal_minor, cur)} but the line totals"
                    f" add up to {format_money(line_sum, cur)}"
                )
                largest = max(largest, abs(line_sum - invoice.subtotal_minor))

        expected_total = invoice.subtotal_minor + invoice.tax_minor
        if expected_total != invoice.total_minor:
            evidence += [
                _ev(
                    "invoice", invoice.invoice_id, "subtotal",
                    format_money(invoice.subtotal_minor, cur),
                ),
                _ev("invoice", invoice.invoice_id, "tax", format_money(invoice.tax_minor, cur)),
                _ev("invoice", invoice.invoice_id, "total", format_money(invoice.total_minor, cur)),
            ]
            problems.append(
                f"total is {format_money(invoice.total_minor, cur)} but subtotal + tax is"
                f" {format_money(expected_total, cur)}"
            )
            largest = max(largest, abs(expected_total - invoice.total_minor))

        if not problems:
            return []
        unique_evidence = list({(e.record_id, e.field): e for e in evidence}.values())
        return [
            Finding(
                finding_id=_finding_id(FindingType.TOTAL_INCONSISTENCY, invoice.invoice_id),
                type=FindingType.TOTAL_INCONSISTENCY,
                severity=_severity(largest, self.config, Severity.LOW),
                invoice_id=invoice.invoice_id,
                vendor_id=invoice.vendor_id,
                amount_minor=largest,
                currency=cur,
                evidence=unique_evidence,
                explanation=(
                    f"Invoice {invoice.invoice_id} does not add up: {'; '.join(problems)}."
                ),
            )
        ]

    # -- payments ---------------------------------------------------------

    def _payments(self, invoice: Invoice) -> list[Finding]:
        payments = self.data.payments.get(invoice.invoice_id, [])
        if not payments:
            return []
        cur = invoice.currency
        evidence = [
            _ev("invoice", invoice.invoice_id, "total", format_money(invoice.total_minor, cur))
        ]
        evidence += [
            _ev("payment", p.payment_id, "amount", format_money(p.amount_minor, p.currency))
            for p in payments
        ]
        payment_ids = [p.payment_id for p in payments]
        foreign = [p for p in payments if p.currency != cur]
        if foreign:
            # Never add up amounts in different currencies.
            return [
                Finding(
                    finding_id=_finding_id(FindingType.PAYMENT_MISMATCH, invoice.invoice_id),
                    type=FindingType.PAYMENT_MISMATCH,
                    severity=Severity.MEDIUM,
                    invoice_id=invoice.invoice_id,
                    vendor_id=invoice.vendor_id,
                    related_record_ids=payment_ids,
                    evidence=evidence,
                    explanation=(
                        f"Invoice {invoice.invoice_id} is in {cur} but payment(s)"
                        f" {', '.join(p.payment_id for p in foreign)} are in another currency."
                        " The amounts were not compared."
                    ),
                )
            ]
        paid = sum(p.amount_minor for p in payments)
        difference = paid - invoice.total_minor
        if abs(difference) <= self.config.payment_tolerance_minor:
            return []
        amount = abs(difference)
        if difference > 0:
            floor = Severity.MEDIUM
            outcome = f"overpaid by {format_money(amount, cur)}"
        else:
            floor = Severity.LOW
            outcome = f"short by {format_money(amount, cur)}"
        return [
            Finding(
                finding_id=_finding_id(FindingType.PAYMENT_MISMATCH, invoice.invoice_id),
                type=FindingType.PAYMENT_MISMATCH,
                severity=_severity(amount, self.config, floor),
                invoice_id=invoice.invoice_id,
                vendor_id=invoice.vendor_id,
                related_record_ids=payment_ids,
                amount_minor=amount,
                currency=cur,
                evidence=evidence,
                explanation=(
                    f"{len(payments)} payment(s) totalling {format_money(paid, cur)} were recorded"
                    f" against invoice {invoice.invoice_id}, whose total is"
                    f" {format_money(invoice.total_minor, cur)}: {outcome}."
                ),
            )
        ]

    # -- supplier ---------------------------------------------------------

    def _supplier(self, invoice: Invoice) -> list[Finding]:
        vendor = self.data.vendors.get(invoice.vendor_id)
        if vendor is None or not invoice.vendor_name:
            return []
        on_invoice = normalize_vendor_name(invoice.vendor_name)
        on_file = normalize_vendor_name(vendor.name)
        if on_invoice == on_file:
            return []
        score = similarity(on_invoice, on_file)
        if score >= self.config.vendor_similarity_threshold:
            severity = Severity.LOW
            verdict = "a close variant of"
        else:
            severity = Severity.MEDIUM
            verdict = "materially different from"
        return [
            Finding(
                finding_id=_finding_id(FindingType.SUPPLIER_INCONSISTENCY, invoice.invoice_id),
                type=FindingType.SUPPLIER_INCONSISTENCY,
                severity=severity,
                invoice_id=invoice.invoice_id,
                vendor_id=invoice.vendor_id,
                currency=invoice.currency,
                evidence=[
                    _ev("invoice", invoice.invoice_id, "vendor_name", invoice.vendor_name),
                    _ev("invoice", invoice.invoice_id, "vendor_id", invoice.vendor_id),
                    _ev("vendor", vendor.vendor_id, "name", vendor.name),
                ],
                explanation=(
                    f"Invoice {invoice.invoice_id} names the supplier {invoice.vendor_name!r},"
                    f" {verdict} the name on file for {vendor.vendor_id} ({vendor.name!r})."
                    f" Name similarity after normalization: {score:.2f}."
                ),
            )
        ]


def detect(
    data: Dataset, matches: MatchResult, config: DetectionConfig | None = None
) -> list[Finding]:
    return RulesDetector(data, matches, config).run()
