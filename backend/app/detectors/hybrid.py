"""Pipeline C: rules first, a model only where the rules cannot be sure.

The rules run on everything. An invoice is escalated to the model only when
the rules' own state shows they lacked what they needed:

    no_po_link                    no purchase order could be linked
    inferred_po_link              the PO link was inferred from line items
    unmatched_lines               some invoice lines matched no PO line
    payment_shortfall_with_notes  paid less than the total, and the invoice
                                  carries free-text notes that may state terms

None of these look at whether a finding is right; they are facts about the
matching step. For an escalated invoice the model's verdict is used only for
the finding types that trigger put in doubt. Every other rule finding stands,
and nothing the model says can remove it:

    trigger                        model decides           model may add
    no_po_link                     missing_po              price, quantity
    inferred_po_link               -                       price, quantity
    unmatched_lines                -                       price, quantity
    payment_shortfall_with_notes   payment_mismatch        -

If the model call fails, the rules' findings for that invoice are kept as they
were and the failure is recorded.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field

from app.detectors import rules
from app.detectors.llm import InvoiceReview, LLMDetector, LLMRun
from app.schemas.findings import DetectionConfig, Finding, FindingType
from app.schemas.records import Dataset
from app.services.matching import MatchResult, match_records

PRICE_AND_QUANTITY = {FindingType.PRICE_MISMATCH, FindingType.QUANTITY_MISMATCH}

# trigger -> (types the model decides, types the model may add to)
POLICY: dict[str, tuple[set[FindingType], set[FindingType]]] = {
    "no_po_link": ({FindingType.MISSING_PO}, PRICE_AND_QUANTITY),
    "inferred_po_link": (set(), PRICE_AND_QUANTITY),
    "unmatched_lines": (set(), PRICE_AND_QUANTITY),
    "payment_shortfall_with_notes": ({FindingType.PAYMENT_MISMATCH}, set()),
}


@dataclass
class HybridRun:
    findings: list[Finding]
    llm: LLMRun
    escalations: dict[str, list[str]] = field(default_factory=dict)
    rule_findings_replaced: int = 0
    model_findings_ignored: int = 0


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

    merged: list[Finding] = []
    replaced = ignored = 0
    decided_by_model: dict[str, set[FindingType]] = {}
    for invoice_id, triggers in escalations.items():
        if reviews[invoice_id].status != "ok":
            continue  # model unavailable: the rules' findings stand
        decides: set[FindingType] = set()
        may_add: set[FindingType] = set()
        for trigger in triggers:
            decides |= POLICY[trigger][0]
            may_add |= POLICY[trigger][1]
        decided_by_model[invoice_id] = decides
        for finding in model_findings[invoice_id]:
            if finding.type in decides | may_add:
                merged.append(finding)
            else:
                ignored += 1

    for finding in rule_findings:
        if finding.type in decided_by_model.get(finding.invoice_id, set()):
            replaced += 1
            continue
        merged.append(finding.model_copy(update={"pipeline": "hybrid"}))

    return HybridRun(
        findings=merged,
        llm=llm_run,
        escalations=escalations,
        rule_findings_replaced=replaced,
        model_findings_ignored=ignored,
    )
