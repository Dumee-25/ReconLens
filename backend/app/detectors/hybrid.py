"""Pipeline C: rules first, a model only where the rules cannot be sure.

The rules run on everything. An invoice is escalated to the model only when
the rules' own state shows they lacked what they needed:

    no_po_link                    no purchase order could be linked
    inferred_po_link              the PO link was inferred from line items
    unmatched_lines               some invoice lines matched no PO line
    payment_shortfall_with_notes  paid less than the total, and the invoice
                                  carries free-text notes that may state terms

None of these look at whether a finding is right; they are facts about the
matching step. What the model's answer may change is narrow:

    trigger                        what the model can do
    no_po_link                     name the PO. If code verifies it, the
                                   missing-PO flag is dropped, and price or
                                   quantity findings against that PO are added
    inferred_po_link               add price or quantity findings against the
    unmatched_lines                PO the rules linked
    payment_shortfall_with_notes   decide the payment-mismatch flag

The model proposes and code checks. A missing-PO flag stands unless the model
names a purchase order that code confirms: same vendor and currency, ordered
on or before the invoice date, the same number of lines, equal quantities,
and prices within a band. Price and quantity findings are accepted only when
every PO record they cite belongs to the one purchase order in play, and only
when code, doing the arithmetic on the cited records, finds an amount
overbilled. A claim the numbers do not bear out is dropped.

Every other rule finding stands and nothing the model says can remove it. If
the model call fails, the rules' findings for that invoice are kept as they
were and the failure is recorded.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from app.detectors import rules
from app.detectors.llm import InvoiceReview, LLMDetector, LLMRun
from app.schemas.findings import DetectionConfig, Finding, FindingType
from app.schemas.records import Dataset, Invoice
from app.services.matching import MatchResult, match_records

PRICE_AND_QUANTITY = {FindingType.PRICE_MISMATCH, FindingType.QUANTITY_MISMATCH}
PO_TRIGGERS = {"no_po_link", "inferred_po_link", "unmatched_lines"}


@dataclass
class HybridRun:
    findings: list[Finding]
    llm: LLMRun
    escalations: dict[str, list[str]] = field(default_factory=dict)
    rule_findings_replaced: int = 0
    model_findings_ignored: int = 0
    po_links_verified: int = 0
    po_links_not_verified: int = 0
    # Counted within model_findings_ignored.
    model_findings_failed_arithmetic: int = 0


def escalation_triggers(data: Dataset, matches: MatchResult) -> dict[str, list[str]]:
    """Which invoices go to the model, and why."""
    escalations: dict[str, list[str]] = {}
    for invoice_id, invoice in data.invoices.items():
        match = matches.invoices[invoice_id]
        triggers: list[str] = []
        if match.po_id is None:
            triggers.append("no_po_link")
        else:
            if not match.is_certain:
                triggers.append("inferred_po_link")
            if any(line.po_line is None for line in match.line_matches):
                triggers.append("unmatched_lines")
        payments = [p for p in data.payments.get(invoice_id, []) if p.currency == invoice.currency]
        paid = sum(p.amount_minor for p in payments)
        if payments and paid < invoice.total_minor and invoice.notes.strip():
            triggers.append("payment_shortfall_with_notes")
        if triggers:
            escalations[invoice_id] = triggers
    return escalations


def po_matches_invoice(
    data: Dataset, invoice: Invoice, po_id: str, config: DetectionConfig
) -> bool:
    """Check a model's claim that ``po_id`` is the order this invoice bills.

    Uses numbers only, so it holds whatever the descriptions say: the same
    count of lines, and, pairing lines by quantity, equal quantities with unit
    prices inside the configured band.
    """
    po = data.purchase_orders.get(po_id)
    if (
        po is None
        or po.vendor_id != invoice.vendor_id
        or po.currency != invoice.currency
        or po.order_date > invoice.invoice_date
    ):
        return False
    invoice_lines = sorted(
        data.invoice_lines.get(invoice.invoice_id, []),
        key=lambda ln: (ln.quantity, ln.unit_price_minor),
    )
    po_lines = sorted(
        data.po_lines.get(po_id, []), key=lambda ln: (ln.quantity, ln.unit_price_minor)
    )
    if not invoice_lines or len(invoice_lines) != len(po_lines):
        return False
    band = config.po_verification_price_band_pct
    return all(
        billed.quantity == ordered.quantity
        and abs(billed.unit_price_minor - ordered.unit_price_minor) * 100
        <= band * ordered.unit_price_minor
        for billed, ordered in zip(invoice_lines, po_lines, strict=True)
    )


def _cited_po_ids(finding: Finding, data: Dataset) -> set[str]:
    """Every purchase order a finding's evidence points into."""
    amendments = {a.amendment_id: a.po_id for group in data.po_amendments.values() for a in group}
    cited: set[str] = set()
    for item in finding.evidence:
        parent = item.record_id.rsplit("#", 1)[0]
        if item.record_type == "po_line" or item.record_type == "purchase_order":
            cited.add(parent)
        elif item.record_type in ("receipt_line", "goods_receipt"):
            receipt = data.goods_receipts.get(parent)
            cited.add(receipt.po_id if receipt else "?")
        elif item.record_type == "po_amendment":
            cited.add(amendments.get(item.record_id, "?"))
    return cited


def run_hybrid(
    data: Dataset,
    detector: LLMDetector,
    config: DetectionConfig | None = None,
    *,
    only: set[str] | None = None,
) -> HybridRun:
    """Run the hybrid pipeline. ``only`` limits model calls to those invoices."""
    config = config or DetectionConfig()
    matches = match_records(data, config)
    rule_findings = rules.detect(data, matches, config)
    escalations = escalation_triggers(data, matches)
    if only is not None:
        escalations = {i: t for i, t in escalations.items() if i in only}

    llm_run = detector.review(sorted(escalations))
    reviews: dict[str, InvoiceReview] = {r.invoice_id: r for r in llm_run.reviews}
    model_findings: dict[str, list[Finding]] = defaultdict(list)
    for finding in llm_run.findings:
        model_findings[finding.invoice_id].append(finding)

    run = HybridRun(findings=[], llm=llm_run, escalations=escalations)
    # Per invoice, the rule finding types the model's answer replaces.
    replaced_types: dict[str, set[FindingType]] = {}
    for invoice_id, triggers in escalations.items():
        review = reviews[invoice_id]
        if review.status != "ok":
            continue  # model unavailable: the rules' findings stand
        replaces: set[FindingType] = set()
        accepts: set[FindingType] = set()
        po_in_play = matches.invoices[invoice_id].po_id

        if "no_po_link" in triggers:
            named = review.matched_po_id
            shown = review.records_shown.get("purchase_order", [])
            if (
                named
                and named in shown
                and po_matches_invoice(data, data.invoices[invoice_id], named, config)
            ):
                run.po_links_verified += 1
                po_in_play = named
                replaces.add(FindingType.MISSING_PO)
            else:
                run.po_links_not_verified += 1
        if "payment_shortfall_with_notes" in triggers:
            replaces.add(FindingType.PAYMENT_MISMATCH)
            accepts.add(FindingType.PAYMENT_MISMATCH)
        if po_in_play is not None and PO_TRIGGERS & set(triggers):
            accepts |= PRICE_AND_QUANTITY

        replaced_types[invoice_id] = replaces
        for finding in model_findings[invoice_id]:
            keep = finding.type in accepts
            if keep and finding.type in PRICE_AND_QUANTITY:
                # Only against the purchase order in play, never some other one.
                keep = _cited_po_ids(finding, data) == {po_in_play}
                if keep and finding.amount_minor is None:
                    # The model says the price or quantity is over, but the records
                    # it cites show no overbilling when code does the arithmetic.
                    keep = False
                    run.model_findings_failed_arithmetic += 1
            if keep:
                run.findings.append(finding)
            else:
                run.model_findings_ignored += 1

    for finding in rule_findings:
        if finding.type in replaced_types.get(finding.invoice_id, set()):
            run.rule_findings_replaced += 1
            continue
        run.findings.append(finding.model_copy(update={"pipeline": "hybrid"}))
    return run
