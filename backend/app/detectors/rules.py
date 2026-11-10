"""Pipeline A: deterministic rules.

Every finding cites the exact source fields it rests on, and every amount is
computed here in integer minor units. A finding is a flag for human review,
not a conclusion about intent.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass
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
from app.services.matching import InvoiceMatch, LineMatch, MatchResult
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


@dataclass(frozen=True)
class BilledLine:
    """An invoice line restated in the unit of measure of its PO line.

    ``pack_size`` is 1 unless the PO orders by the pack and the invoice bills
    by the single unit; then quantity and price are converted to packs.
    """

    line: InvoiceLine
    po_line: POLine
    quantity: Decimal
    unit_price_minor: int
    pack_size: int = 1


def detect_pack_size(line: InvoiceLine, po_line: POLine, approved_price_minor: int) -> int:
    """Units per pack when an invoice bills single units against a pack order.

    All three must hold: the invoiced quantity is a whole multiple of the PO
    quantity, that multiple is a number written in the PO line description
    (``AA Batteries 24 Pack``), and the converted price is closer to the
    approved price than the price as invoiced.
    """
    if line.quantity <= po_line.quantity:
        return 1
    ratio = line.quantity / po_line.quantity
    if ratio != ratio.to_integral_value():
        return 1
    size = int(ratio)
    if size < 2 or size not in {int(n) for n in re.findall(r"\d+", po_line.description)}:
        return 1
    converted = line.unit_price_minor * size
    if abs(converted - approved_price_minor) >= abs(line.unit_price_minor - approved_price_minor):
        return 1
    return size


class RulesDetector:
    def __init__(self, data: Dataset, matches: MatchResult, config: DetectionConfig | None = None):
        self.data = data
        self.matches = matches
        self.config = config or DetectionConfig()

    def run(self) -> list[Finding]:
        self.billed = {
            invoice_id: self._billed_lines(self.data.invoices[invoice_id], match)
            for invoice_id, match in self.matches.invoices.items()
        }
        findings = self._duplicates()
        # A resubmitted invoice is one problem, not also a second delivery
        # billed, so duplicates stay out of the running totals per PO line.
        self.duplicate_ids = {f.invoice_id for f in findings}
        self.billing_history = self._billing_history()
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

    # -- shared views of the data ---------------------------------------

    def _billed_lines(self, invoice: Invoice, match: InvoiceMatch) -> list[BilledLine]:
        if match.po_id is None:
            return []
        amendments = self.data.po_amendments.get(match.po_id, [])
        billed: list[BilledLine] = []
        for line_match in match.line_matches:
            billed_line = self._billed_line(invoice, line_match, amendments)
            if billed_line is not None:
                billed.append(billed_line)
        return billed

    @staticmethod
    def _billed_line(
        invoice: Invoice, line_match: LineMatch, amendments: list[POAmendment]
    ) -> BilledLine | None:
        line, po_line = line_match.invoice_line, line_match.po_line
        if po_line is None:
            return None
        approved, _ = applicable_po_price(po_line, amendments, invoice.invoice_date)
        size = detect_pack_size(line, po_line, approved)
        return BilledLine(
            line=line,
            po_line=po_line,
            quantity=line.quantity / size,
            unit_price_minor=line.unit_price_minor * size,
            pack_size=size,
        )

    def _billing_history(self) -> dict[tuple[str, int], list[tuple[date, str, BilledLine]]]:
        """For each PO line: (invoice date, invoice id, billed line), oldest first."""
        history: dict[tuple[str, int], list[tuple[date, str, BilledLine]]] = defaultdict(list)
        for invoice_id, billed in self.billed.items():
            if invoice_id in self.duplicate_ids:
                continue
            invoice_date = self.data.invoices[invoice_id].invoice_date
            for entry in billed:
                key = (entry.po_line.po_id, entry.po_line.line_no)
                history[key].append((invoice_date, invoice_id, entry))
        for entries in history.values():
            entries.sort(key=lambda entry: entry[:2])
        return history

    def _received_quantity(self, po_id: str, line_no: int) -> Decimal:
        return self._received(po_id, line_no)[0]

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
        findings: list[Finding] = []
        flagged: set[str] = set()

        # Exact: same vendor record, invoice number and total.
        exact_groups: dict[tuple, list[Invoice]] = defaultdict(list)
        for invoice in self.data.invoices.values():
            key = (
                invoice.vendor_id, invoice.currency, invoice.total_minor,
                invoice.invoice_number.casefold(),
            )
            exact_groups[key].append(invoice)
        for group in exact_groups.values():
            group.sort(key=lambda inv: (inv.invoice_date, inv.invoice_id))
            for later in group[1:]:
                findings.append(self._duplicate_finding(group[0], later, exact=True))
                flagged.add(later.invoice_id)

        # Near: the same goods at the same prices, billed again.
        near_groups: dict[tuple, list[Invoice]] = defaultdict(list)
        for invoice in self.data.invoices.values():
            signature = self._line_signature(invoice.invoice_id)
            if signature:
                near_groups[(invoice.currency, signature)].append(invoice)
        for group in near_groups.values():
            if len(group) < 2:
                continue
            group.sort(key=lambda inv: (inv.invoice_date, inv.invoice_id))
            for position, later in enumerate(group[1:], start=1):
                if later.invoice_id in flagged:
                    continue
                near = next(
                    (e for e in group[:position] if self._is_near_duplicate(e, later)), None
                )
                if near is not None:
                    findings.append(self._duplicate_finding(near, later, exact=False))
                    flagged.add(later.invoice_id)
        return findings

    def _same_supplier(self, a: Invoice, b: Invoice) -> bool:
        """Same vendor record, or two vendor records that name the same supplier."""
        if a.vendor_id == b.vendor_id:
            return True
        vendor_a, vendor_b = self.data.vendors.get(a.vendor_id), self.data.vendors.get(b.vendor_id)
        if vendor_a is None or vendor_b is None:
            return False
        name_a, name_b = normalize_vendor_name(vendor_a.name), normalize_vendor_name(vendor_b.name)
        tokens_a, tokens_b = name_a.split(), name_b.split()
        shorter, longer = sorted((tokens_a, tokens_b), key=len)
        if len(shorter) >= 2 and longer[: len(shorter)] == shorter:
            # "Acme Supply" and "Acme Supply Accounts Receivable".
            return True
        return similarity(name_a, name_b) >= self.config.vendor_alias_similarity_threshold

    def _totals_close(self, a: Invoice, b: Invoice) -> bool:
        difference = abs(a.total_minor - b.total_minor)
        larger = max(abs(a.total_minor), abs(b.total_minor))
        return difference * 100 <= self.config.near_duplicate_total_tolerance_pct * larger

    def _fits_within_received(self, earlier: Invoice, later: Invoice) -> bool:
        """True when two invoices on one PO together bill no more than was received."""
        combined: dict[tuple[str, int], Decimal] = defaultdict(Decimal)
        for invoice in (earlier, later):
            billed = self.billed[invoice.invoice_id]
            if len(billed) != len(self.data.invoice_lines.get(invoice.invoice_id, [])):
                return False  # an unmatched line: cannot tell
            for entry in billed:
                combined[(entry.po_line.po_id, entry.po_line.line_no)] += entry.quantity
        return bool(combined) and all(
            quantity <= self._received_quantity(po_id, line_no)
            for (po_id, line_no), quantity in combined.items()
        )

    def _is_near_duplicate(self, earlier: Invoice, later: Invoice) -> bool:
        if (later.invoice_date - earlier.invoice_date).days > self.config.near_duplicate_window_days:
            return False
        if not self._totals_close(earlier, later):
            return False
        po_a = self.matches.invoices[earlier.invoice_id].po_id
        po_b = self.matches.invoices[later.invoice_id].po_id
        if po_a and po_b and po_a != po_b:
            # Two different purchase orders: repeat business, not a resubmission.
            return False
        same_po = bool(po_a) and po_a == po_b
        if not (same_po or self._same_supplier(earlier, later)):
            return False
        # Equal instalments of one order look identical but are legitimate.
        return not (same_po and self._fits_within_received(earlier, later))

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
            if earlier.vendor_id == later.vendor_id:
                supplier = "the same vendor"
            else:
                supplier = f"a different vendor record ({later.vendor_id} vs {earlier.vendor_id})"
                for inv in (earlier, later):
                    vendor = self.data.vendors.get(inv.vendor_id)
                    if vendor is not None:
                        evidence.append(_ev("vendor", vendor.vendor_id, "name", vendor.name))
            if earlier.total_minor == later.total_minor:
                total = f"the same total ({amount})"
            else:
                earlier_amount = format_money(earlier.total_minor, earlier.currency)
                total = f"nearly the same total ({amount} vs {earlier_amount})"
            explanation = (
                f"Invoice {later.invoice_id} ({later.invoice_number!r}) has {supplier}, the same"
                f" line items and {total} as {earlier.invoice_id}"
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
        for billed in self.billed[invoice.invoice_id]:
            findings += self._price(invoice, match, billed, amendments)
            findings += self._quantity(invoice, match, billed)
        return findings

    @staticmethod
    def _pack_note(billed: BilledLine) -> str:
        if billed.pack_size == 1:
            return ""
        return (
            f" The invoice bills single units against a PO for packs of {billed.pack_size}"
            f" ({billed.line.quantity} unit(s) = {billed.quantity} pack(s)); figures are per pack."
        )

    @staticmethod
    def _pack_evidence(billed: BilledLine, line_id: str, po_line_id: str) -> list[EvidenceField]:
        if billed.pack_size == 1:
            return []
        return [
            _ev("invoice_line", line_id, "description", billed.line.description),
            _ev("po_line", po_line_id, "description", billed.po_line.description),
            _ev("po_line", po_line_id, "quantity", billed.po_line.quantity),
        ]

    def _price(
        self,
        invoice: Invoice,
        match: InvoiceMatch,
        billed: BilledLine,
        amendments: list[POAmendment],
    ) -> list[Finding]:
        line, po_line = billed.line, billed.po_line
        approved, amendment = applicable_po_price(po_line, amendments, invoice.invoice_date)
        difference = billed.unit_price_minor - approved
        if abs(difference) <= self.config.price_tolerance_minor:
            return []
        cur = invoice.currency
        line_id = f"{invoice.invoice_id}#{line.line_no}"
        po_line_id = f"{po_line.po_id}#{po_line.line_no}"
        evidence = [
            _ev("invoice_line", line_id, "unit_price", format_money(line.unit_price_minor, cur)),
            _ev("invoice_line", line_id, "quantity", line.quantity),
            _ev("po_line", po_line_id, "unit_price", format_money(po_line.unit_price_minor, cur)),
            *self._pack_evidence(billed, line_id, po_line_id),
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
        amount = extend(billed.quantity, difference) if difference > 0 else None
        unit = "pack" if billed.pack_size > 1 else "unit"
        if amount is not None:
            impact = f"Overbilled by {format_money(amount, cur)} across {billed.quantity} {unit}(s)."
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
                    f" {format_money(billed.unit_price_minor, cur)} per {unit} against {basis}."
                    f" {impact}{self._pack_note(billed)}{_link_note(match)}"
                ),
                link_method=match.po_method,
                link_confidence=match.po_confidence,
            )
        ]

    def _quantity(self, invoice: Invoice, match: InvoiceMatch, billed: BilledLine) -> list[Finding]:
        line, po_line = billed.line, billed.po_line
        received, receipt_evidence = self._received(po_line.po_id, po_line.line_no)
        # What earlier invoices have already billed against this PO line.
        earlier: list[tuple[date, str, BilledLine]] = []
        if invoice.invoice_id not in self.duplicate_ids:
            this = (invoice.invoice_date, invoice.invoice_id)
            earlier = [
                entry
                for entry in self.billing_history[(po_line.po_id, po_line.line_no)]
                if entry[:2] < this
            ]
        already = sum((entry[2].quantity for entry in earlier), Decimal(0))
        if already + billed.quantity <= received:
            return []
        cur = invoice.currency
        excess = min(billed.quantity, already + billed.quantity - received)
        amount = extend(excess, billed.unit_price_minor)
        line_id = f"{invoice.invoice_id}#{line.line_no}"
        po_line_id = f"{po_line.po_id}#{po_line.line_no}"
        evidence = [
            _ev("invoice_line", line_id, "quantity", line.quantity),
            _ev("invoice_line", line_id, "unit_price", format_money(line.unit_price_minor, cur)),
            _ev("po_line", po_line_id, "quantity", po_line.quantity),
            *self._pack_evidence(billed, line_id, po_line_id)[:2],
            *receipt_evidence,
        ]
        earlier_ids = [entry[1] for entry in earlier]
        for _, earlier_id, prior in earlier:
            prior_line_id = f"{earlier_id}#{prior.line.line_no}"
            evidence.append(_ev("invoice_line", prior_line_id, "quantity", prior.line.quantity))
        receipts = sorted({e.record_id.rsplit("#", 1)[0] for e in receipt_evidence})
        seen = f"{len(receipts)} goods receipt(s)" if receipts else "no goods receipt on file"
        unit = "pack" if billed.pack_size > 1 else "unit"
        if earlier:
            billing = (
                f"bills {billed.quantity} {unit}(s) on top of {already} already billed by"
                f" {', '.join(earlier_ids)}, {already + billed.quantity} in total, but"
            )
        else:
            billing = f"bills {billed.quantity} {unit}(s) but"
        return [
            Finding(
                finding_id=_finding_id(
                    FindingType.QUANTITY_MISMATCH, invoice.invoice_id, str(line.line_no)
                ),
                type=FindingType.QUANTITY_MISMATCH,
                severity=_severity(amount, self.config, Severity.LOW),
                invoice_id=invoice.invoice_id,
                vendor_id=invoice.vendor_id,
                related_record_ids=[po_line.po_id, *receipts, *earlier_ids],
                amount_minor=amount,
                currency=cur,
                evidence=evidence,
                explanation=(
                    f"Invoice {invoice.invoice_id} line {line.line_no} {billing} {received}"
                    f" were received against {po_line.po_id} line {po_line.line_no} ({seen})."
                    f" The {excess} {unit}(s) not received are worth"
                    f" {format_money(amount, cur)} at the invoiced price."
                    f"{self._pack_note(billed)}{_link_note(match)}"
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
