"""Known-answer cases for the rules detector."""

from datetime import date

from app.detectors import rules
from app.schemas.findings import DetectionConfig, Finding, FindingType, Severity
from app.services.matching import match_records

MONITORS = [("MON-24", "Dell 24in Monitor", 20, 18000)]
MIXED = [("MON-24", "Dell 24in Monitor", 20, 18000), ("KBD-1", "Wireless Keyboard", 5, 4500)]


def detect(builder, config: DetectionConfig | None = None) -> list[Finding]:
    return rules.detect(builder.data, match_records(builder.data, config), config)


def kinds(findings: list[Finding]) -> list[FindingType]:
    return sorted(f.type for f in findings)


def cited(finding: Finding) -> set[tuple[str, str]]:
    return {(e.record_type, e.field) for e in finding.evidence}


def test_fully_reconciled_records_raise_nothing(builder):
    builder.reconciled("1", MONITORS).reconciled("2", MIXED, tax=3000)
    assert detect(builder) == []


# -- price ------------------------------------------------------------------


def test_price_mismatch_from_the_specification_example(builder):
    # PO: 20 monitors at $180. Invoice: 20 monitors at $195. Difference: $300.
    builder.po("PO-1", MONITORS).receipt("GR-1", "PO-1", {1: 20})
    builder.invoice("I-1", [("MON-24", "Dell 24in Monitor", 20, 19500)], po_id="PO-1")
    (finding,) = detect(builder)
    assert finding.type == FindingType.PRICE_MISMATCH
    assert finding.amount_minor == 30000
    assert finding.currency == "USD"
    assert finding.invoice_id == "I-1"
    assert finding.related_record_ids == ["PO-1"]
    assert finding.detection_method == "rule"
    assert {("invoice_line", "unit_price"), ("po_line", "unit_price")} <= cited(finding)
    assert "USD 300.00" in finding.explanation


def test_price_below_po_is_flagged_without_exposure(builder):
    builder.po("PO-1", MONITORS).receipt("GR-1", "PO-1", {1: 20})
    builder.invoice("I-1", [("MON-24", "Dell 24in Monitor", 20, 17000)], po_id="PO-1")
    (finding,) = detect(builder)
    assert finding.type == FindingType.PRICE_MISMATCH
    assert finding.amount_minor is None


def test_price_tolerance_is_configurable(builder):
    builder.po("PO-1", MONITORS).receipt("GR-1", "PO-1", {1: 20})
    builder.invoice("I-1", [("MON-24", "Dell 24in Monitor", 20, 18001)], po_id="PO-1")
    assert kinds(detect(builder)) == [FindingType.PRICE_MISMATCH]
    assert detect(builder, DetectionConfig(price_tolerance_minor=1)) == []


def test_amendment_in_force_makes_the_new_price_valid(builder):
    builder.po("PO-1", MONITORS).receipt("GR-1", "PO-1", {1: 20})
    builder.amendment("AMD-1", "PO-1", 1, 19500, date(2026, 1, 10))
    builder.invoice(
        "I-1", [("MON-24", "Dell 24in Monitor", 20, 19500)], po_id="PO-1",
        invoice_date=date(2026, 1, 15),
    )
    assert detect(builder) == []


def test_amendment_not_yet_in_force_does_not_excuse_the_price(builder):
    builder.po("PO-1", MONITORS).receipt("GR-1", "PO-1", {1: 20})
    builder.amendment("AMD-1", "PO-1", 1, 19500, date(2026, 2, 1))
    builder.invoice(
        "I-1", [("MON-24", "Dell 24in Monitor", 20, 19500)], po_id="PO-1",
        invoice_date=date(2026, 1, 15),
    )
    (finding,) = detect(builder)
    assert finding.type == FindingType.PRICE_MISMATCH
    assert finding.amount_minor == 30000
    assert ("po_amendment", "effective_date") in cited(finding)


def test_finding_on_an_inferred_po_link_says_so(builder):
    builder.po("PO-1", MONITORS).receipt("GR-1", "PO-1", {1: 20})
    builder.invoice("I-1", [("MON-24", "Dell 24in Monitor", 20, 19500)])
    (finding,) = detect(builder)
    assert finding.type == FindingType.PRICE_MISMATCH
    assert finding.link_method == "fuzzy_lines"
    assert finding.link_confidence < 0.95
    assert "inferred" in finding.explanation


# -- quantity ---------------------------------------------------------------


def test_quantity_billed_above_quantity_received(builder):
    builder.po("PO-1", MONITORS).receipt("GR-1", "PO-1", {1: 17})
    builder.invoice("I-1", MONITORS, po_id="PO-1")
    (finding,) = detect(builder)
    assert finding.type == FindingType.QUANTITY_MISMATCH
    assert finding.amount_minor == 3 * 18000
    assert {("invoice_line", "quantity"), ("receipt_line", "quantity_received")} <= cited(finding)
    assert "GR-1" in finding.related_record_ids


def test_split_deliveries_are_added_together(builder):
    builder.po("PO-1", MONITORS)
    builder.receipt("GR-1", "PO-1", {1: 12}).receipt("GR-2", "PO-1", {1: 8})
    builder.invoice("I-1", MONITORS, po_id="PO-1")
    assert detect(builder) == []


def test_nothing_received_at_all(builder):
    builder.po("PO-1", MONITORS).invoice("I-1", MONITORS, po_id="PO-1")
    (finding,) = detect(builder)
    assert finding.type == FindingType.QUANTITY_MISMATCH
    assert finding.amount_minor == 20 * 18000
    assert "no goods receipt on file" in finding.explanation


# -- duplicates -------------------------------------------------------------


def test_exact_duplicate_flags_the_later_invoice(builder):
    builder.reconciled("1", MONITORS, number="INV-500")
    builder.invoice(
        "I-2", MONITORS, number="inv-500", po_id="PO-1", invoice_date=date(2026, 1, 25)
    )
    (finding,) = detect(builder)
    assert finding.type == FindingType.DUPLICATE_INVOICE
    assert finding.invoice_id == "I-2"
    assert finding.related_record_ids == ["I-1"]
    assert finding.amount_minor == 360000
    assert finding.severity == Severity.HIGH


def test_near_duplicate_with_altered_invoice_number(builder):
    builder.reconciled("1", MONITORS, number="INV-500")
    builder.invoice(
        "I-2", MONITORS, number="INV-500-A", po_id="PO-1", invoice_date=date(2026, 1, 25)
    )
    (finding,) = detect(builder)
    assert finding.type == FindingType.NEAR_DUPLICATE
    assert finding.invoice_id == "I-2"
    assert finding.related_record_ids == ["I-1"]


def test_repeat_orders_on_separate_pos_are_not_duplicates(builder):
    builder.reconciled("1", MONITORS, number="INV-500")
    builder.reconciled("2", MONITORS, number="INV-501", invoice_date=date(2026, 2, 14))
    assert detect(builder) == []


def test_outside_the_duplicate_window_it_is_still_billing_twice(builder):
    builder.reconciled("1", MONITORS, number="INV-500")
    builder.invoice(
        "I-2", MONITORS, number="INV-777", po_id="PO-1", invoice_date=date(2026, 6, 1)
    )
    # Too far apart to call a resubmission, but the PO line is now billed twice.
    (finding,) = detect(builder)
    assert finding.type == FindingType.QUANTITY_MISMATCH
    assert finding.invoice_id == "I-2"


def test_duplicate_is_not_also_reported_as_a_quantity_mismatch(builder):
    builder.reconciled("1", MONITORS, number="INV-500")
    builder.invoice(
        "I-2", MONITORS, number="INV-500-A", po_id="PO-1", invoice_date=date(2026, 1, 25)
    )
    assert kinds(detect(builder)) == [FindingType.NEAR_DUPLICATE]


def test_near_duplicate_with_a_slightly_different_total(builder):
    builder.reconciled("1", MONITORS, number="INV-500", tax=28800)
    builder.invoice(
        "I-2", MONITORS, number="INV-500-A", po_id="PO-1", tax=28837,
        invoice_date=date(2026, 1, 25),
    )
    (finding,) = detect(builder)
    assert finding.type == FindingType.NEAR_DUPLICATE
    assert finding.amount_minor == 360000 + 28837
    assert "nearly the same total" in finding.explanation


def test_same_goods_at_a_clearly_different_total_is_not_a_near_duplicate(builder):
    builder.po("PO-1", MONITORS).receipt("GR-1", "PO-1", {1: 20})
    builder.invoice("I-1", MONITORS, tax=0)
    builder.invoice("I-2", MONITORS, number="X-9", tax=36000, invoice_date=date(2026, 1, 25))
    assert FindingType.NEAR_DUPLICATE not in kinds(detect(builder))


def test_near_duplicate_under_a_second_vendor_record(builder):
    builder.vendor("V2", "ACME SUPPLY LTD - Accounts Receivable")
    builder.reconciled("1", MONITORS, number="INV-500")
    builder.invoice(
        "I-2", MONITORS, number="INV-500", vendor_id="V2", invoice_date=date(2026, 1, 25)
    )
    findings = detect(builder)
    (duplicate,) = [f for f in findings if f.type == FindingType.NEAR_DUPLICATE]
    assert duplicate.invoice_id == "I-2"
    assert duplicate.related_record_ids == ["I-1"]
    assert ("vendor", "name") in cited(duplicate)
    assert "different vendor record" in duplicate.explanation


def test_unrelated_vendors_with_the_same_goods_are_not_duplicates(builder):
    builder.vendor("V2", "Zenith Trading Partners Inc")
    builder.reconciled("1", MONITORS, number="INV-500")
    builder.po("PO-2", MONITORS, vendor_id="V2").receipt("GR-2", "PO-2", {1: 20})
    builder.invoice(
        "I-2", MONITORS, number="Z-1", vendor_id="V2", po_id="PO-2",
        invoice_date=date(2026, 1, 25),
    )
    assert detect(builder) == []


def test_another_vendor_billing_the_same_po_for_the_same_goods(builder):
    builder.vendor("V2", "Zenith Trading Partners Inc")
    builder.reconciled("1", MONITORS, number="INV-500")
    builder.invoice(
        "I-2", MONITORS, number="Z-1", vendor_id="V2", po_id="PO-1",
        invoice_date=date(2026, 1, 25),
    )
    assert kinds(detect(builder)) == [FindingType.NEAR_DUPLICATE]


# -- billing one PO over several invoices -----------------------------------

FIRST_PART = [("MON-24", "Dell 24in Monitor", 12, 18000)]
SECOND_PART = [("MON-24", "Dell 24in Monitor", 8, 18000)]


def test_part_billing_within_what_was_received_is_fine(builder):
    builder.po("PO-1", MONITORS).receipt("GR-1", "PO-1", {1: 12}).receipt("GR-2", "PO-1", {1: 8})
    builder.invoice("I-1", FIRST_PART, po_id="PO-1")
    builder.invoice("I-2", SECOND_PART, po_id="PO-1", invoice_date=date(2026, 1, 28))
    assert detect(builder) == []


def test_second_invoice_bills_more_than_was_left(builder):
    builder.po("PO-1", MONITORS).receipt("GR-1", "PO-1", {1: 12}).receipt("GR-2", "PO-1", {1: 8})
    builder.invoice("I-1", FIRST_PART, po_id="PO-1")
    builder.invoice(
        "I-2", [("MON-24", "Dell 24in Monitor", 11, 18000)], po_id="PO-1",
        invoice_date=date(2026, 1, 28),
    )
    (finding,) = detect(builder)
    assert finding.type == FindingType.QUANTITY_MISMATCH
    assert finding.invoice_id == "I-2"
    assert finding.amount_minor == 3 * 18000  # 12 + 11 billed, 20 received
    assert "I-1" in finding.related_record_ids
    assert "I-1" in finding.explanation
    assert any(e.record_id == "I-1#1" and e.field == "quantity" for e in finding.evidence)


def test_equal_instalments_are_not_near_duplicates(builder):
    half = [("MON-24", "Dell 24in Monitor", 10, 18000)]
    builder.po("PO-1", MONITORS).receipt("GR-1", "PO-1", {1: 20})
    builder.invoice("I-1", half, number="INV-500", po_id="PO-1")
    builder.invoice(
        "I-2", half, number="INV-501", po_id="PO-1", invoice_date=date(2026, 1, 28)
    )
    assert detect(builder) == []
    # A third identical invoice goes past what was received. It is still
    # flagged, as billing beyond receipt rather than as a copy of either one.
    builder.invoice(
        "I-3", half, number="INV-502", po_id="PO-1", invoice_date=date(2026, 2, 5)
    )
    (finding,) = detect(builder)
    assert (finding.type, finding.invoice_id) == (FindingType.QUANTITY_MISMATCH, "I-3")
    assert finding.amount_minor == 10 * 18000


# -- ordered by the pack, billed by the unit --------------------------------

PACKS = [("BAT-AA-24", "AA Batteries 24 Pack", 5, 1608)]


def test_per_unit_billing_that_matches_the_pack_price_is_fine(builder):
    builder.po("PO-1", PACKS).receipt("GR-1", "PO-1", {1: 5})
    builder.invoice("I-1", [("BAT-AA-24", "AA Battery (single cell)", 120, 67)], po_id="PO-1")
    assert detect(builder) == []


def test_per_unit_billing_above_the_pack_price(builder):
    builder.po("PO-1", PACKS).receipt("GR-1", "PO-1", {1: 5})
    builder.invoice("I-1", [("BAT-AA-24", "AA Battery (single cell)", 120, 75)], po_id="PO-1")
    (finding,) = detect(builder)
    assert finding.type == FindingType.PRICE_MISMATCH
    assert finding.amount_minor == 120 * 75 - 5 * 1608
    assert "packs of 24" in finding.explanation
    assert ("po_line", "description") in cited(finding)


def test_per_unit_billing_for_more_packs_than_received(builder):
    builder.po("PO-1", PACKS).receipt("GR-1", "PO-1", {1: 4})
    builder.invoice("I-1", [("BAT-AA-24", "AA Battery (single cell)", 120, 67)], po_id="PO-1")
    (finding,) = detect(builder)
    assert finding.type == FindingType.QUANTITY_MISMATCH
    assert finding.amount_minor == 1608  # one pack not received


def test_a_number_in_the_description_does_not_excuse_a_real_overbilling(builder):
    # 24 monitors billed against a PO for one "24in" monitor, at the PO price.
    builder.po("PO-1", [("MON-24", "Dell 24in Monitor", 1, 18000)]).receipt("GR-1", "PO-1", {1: 1})
    builder.invoice("I-1", [("MON-24", "Dell 24in Monitor", 24, 18000)], po_id="PO-1")
    (finding,) = detect(builder)
    assert finding.type == FindingType.QUANTITY_MISMATCH
    assert finding.amount_minor == 23 * 18000


def test_three_copies_produce_two_duplicate_flags(builder):
    builder.reconciled("1", MONITORS, number="INV-500")
    for n, day in ((2, 20), (3, 25)):
        builder.invoice(
            f"I-{n}", MONITORS, number="INV-500", po_id="PO-1", invoice_date=date(2026, 1, day)
        )
    findings = detect(builder)
    assert kinds(findings) == [FindingType.DUPLICATE_INVOICE] * 2
    assert {f.invoice_id for f in findings} == {"I-2", "I-3"}
    assert len({f.finding_id for f in findings}) == 2


# -- missing PO -------------------------------------------------------------


def test_invoice_without_any_matching_po(builder):
    builder.invoice("I-1", MONITORS)
    builder.invoice("I-2", MIXED, po_id="PO-404")
    findings = detect(builder)
    assert kinds(findings) == [FindingType.MISSING_PO] * 2
    by_invoice = {f.invoice_id: f for f in findings}
    assert by_invoice["I-1"].amount_minor == 360000
    assert "no purchase order reference" in by_invoice["I-1"].explanation
    assert "'PO-404'" in by_invoice["I-2"].explanation
    assert ("invoice", "po_id") in cited(by_invoice["I-2"])


# -- totals -----------------------------------------------------------------


def test_total_that_is_not_subtotal_plus_tax(builder):
    builder.reconciled("1", MONITORS, tax=28800, total=360000 + 28800 + 5000)
    (finding,) = detect(builder)
    assert finding.type == FindingType.TOTAL_INCONSISTENCY
    assert finding.amount_minor == 5000
    assert {("invoice", "subtotal"), ("invoice", "tax"), ("invoice", "total")} <= cited(finding)


def test_line_total_that_is_not_quantity_times_price(builder):
    builder.reconciled("1", MONITORS, line_totals={1: 361200})
    (finding,) = detect(builder)
    assert finding.type == FindingType.TOTAL_INCONSISTENCY
    assert finding.amount_minor == 1200
    assert ("invoice_line", "line_total") in cited(finding)


def test_subtotal_that_is_not_the_sum_of_lines(builder):
    builder.reconciled("1", MIXED, subtotal=380000)
    (finding,) = detect(builder)
    assert finding.type == FindingType.TOTAL_INCONSISTENCY
    assert finding.amount_minor == (360000 + 22500) - 380000


# -- payments ---------------------------------------------------------------


def test_overpayment(builder):
    builder.reconciled("1", MONITORS)
    builder.payment("PAY-1b", "I-1", 360000)  # paid twice
    (finding,) = detect(builder)
    assert finding.type == FindingType.PAYMENT_MISMATCH
    assert finding.amount_minor == 360000
    assert finding.related_record_ids == ["PAY-1", "PAY-1b"]
    assert "overpaid" in finding.explanation


def test_underpayment_is_low_priority(builder):
    builder.po("PO-1", MONITORS).receipt("GR-1", "PO-1", {1: 20})
    builder.invoice("I-1", MONITORS, po_id="PO-1").payment("PAY-1", "I-1", 359000)
    (finding,) = detect(builder)
    assert finding.type == FindingType.PAYMENT_MISMATCH
    assert finding.amount_minor == 1000
    assert finding.severity == Severity.LOW


def test_instalments_that_add_up_and_unpaid_invoices_are_fine(builder):
    builder.po("PO-1", MONITORS).receipt("GR-1", "PO-1", {1: 20})
    builder.invoice("I-1", MONITORS, po_id="PO-1")
    assert detect(builder) == []
    builder.payment("PAY-1", "I-1", 160000).payment("PAY-2", "I-1", 200000)
    assert detect(builder) == []


def test_payment_in_another_currency_is_not_added_up(builder):
    builder.po("PO-1", MONITORS).receipt("GR-1", "PO-1", {1: 20})
    builder.invoice("I-1", MONITORS, po_id="PO-1")
    builder.payment("PAY-1", "I-1", 360000, currency="EUR")
    (finding,) = detect(builder)
    assert finding.type == FindingType.PAYMENT_MISMATCH
    assert finding.amount_minor is None
    assert "not compared" in finding.explanation


# -- supplier ---------------------------------------------------------------


def test_misspelled_supplier_name(builder):
    builder.reconciled("1", MONITORS, vendor_name="Acme Suply Ltd")
    (finding,) = detect(builder)
    assert finding.type == FindingType.SUPPLIER_INCONSISTENCY
    assert finding.severity == Severity.LOW
    assert finding.amount_minor is None
    assert {("invoice", "vendor_name"), ("vendor", "name")} <= cited(finding)


def test_different_supplier_name_is_higher_priority(builder):
    builder.reconciled("1", MONITORS, vendor_name="Zenith Trading Partners")
    (finding,) = detect(builder)
    assert finding.type == FindingType.SUPPLIER_INCONSISTENCY
    assert finding.severity == Severity.MEDIUM


def test_supplier_formatting_differences_are_not_flagged(builder):
    builder.reconciled("1", MONITORS, vendor_name="ACME SUPPLY, LIMITED.")
    assert detect(builder) == []


# -- general ----------------------------------------------------------------


def test_every_finding_cites_evidence_and_ids_are_stable(builder):
    builder.po("PO-1", MIXED).receipt("GR-1", "PO-1", {1: 18, 2: 5})
    builder.invoice(
        "I-1",
        [("MON-24", "Dell 24in Monitor", 20, 19500), ("KBD-1", "Wireless Keyboard", 5, 4500)],
        po_id="PO-1", vendor_name="Acme Suply Ltd", tax=100, total=5,
    )
    builder.payment("PAY-1", "I-1", 999)
    builder.invoice("I-2", MONITORS)
    first = detect(builder)
    assert kinds(first) == sorted(
        [
            FindingType.PRICE_MISMATCH, FindingType.QUANTITY_MISMATCH,
            FindingType.TOTAL_INCONSISTENCY, FindingType.PAYMENT_MISMATCH,
            FindingType.SUPPLIER_INCONSISTENCY, FindingType.MISSING_PO,
        ]
    )
    assert all(f.evidence and f.explanation for f in first)
    assert [f.finding_id for f in first] == [f.finding_id for f in detect(builder)]
    severities = [f.severity for f in first]
    order = [Severity.HIGH, Severity.MEDIUM, Severity.LOW]
    assert severities == sorted(severities, key=order.index)
