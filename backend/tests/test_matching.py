from datetime import date

from app.services.matching import EXACT_ID, FUZZY_LINES, NORMALIZED_ID, match_lines, match_records

MONITORS = [("MON-24", "Dell 24in Monitor", 20, 18000)]
MIXED = [("MON-24", "Dell 24in Monitor", 20, 18000), ("KBD-1", "Wireless Keyboard", 5, 4500)]


def test_exact_po_reference(builder):
    builder.reconciled("1", MONITORS)
    match = match_records(builder.data).invoices["I-1"]
    assert (match.po_id, match.po_method, match.po_confidence) == ("PO-1", EXACT_ID, 1.0)
    assert match.is_certain


def test_po_reference_with_different_formatting(builder):
    builder.po("PO-000123", MONITORS).invoice("I-1", MONITORS, po_id="po 123")
    match = match_records(builder.data).invoices["I-1"]
    assert (match.po_id, match.po_method) == ("PO-000123", NORMALIZED_ID)
    assert match.is_certain


def test_omitted_reference_links_by_line_items_as_uncertain(builder):
    builder.po("PO-1", MIXED).invoice("I-1", MIXED)
    result = match_records(builder.data)
    match = result.invoices["I-1"]
    assert (match.po_id, match.po_method) == ("PO-1", FUZZY_LINES)
    assert not match.is_certain
    assert match.po_confidence < 0.95
    link = next(link for link in result.links if link.source_type == "invoice")
    assert link.method == FUZZY_LINES and link.confidence == match.po_confidence


def test_fuzzy_link_refuses_to_choose_between_equal_candidates(builder):
    builder.po("PO-1", MONITORS).po("PO-2", MONITORS).invoice("I-1", MONITORS)
    assert match_records(builder.data).invoices["I-1"].po_id is None


def test_fuzzy_link_needs_same_vendor_matching_quantities_and_an_earlier_order(builder):
    builder.vendor("V2", "Other Vendor Inc")
    builder.po("PO-A", MONITORS, vendor_id="V2")
    builder.po("PO-B", [("MON-24", "Dell 24in Monitor", 19, 18000)])
    builder.po("PO-C", MONITORS, order_date=date(2026, 3, 1))
    builder.invoice("I-1", MONITORS, invoice_date=date(2026, 1, 15))
    assert match_records(builder.data).invoices["I-1"].po_id is None


def test_fuzzy_link_skips_a_po_already_referenced_by_another_invoice(builder):
    builder.po("PO-1", MONITORS)
    builder.invoice("I-1", MONITORS, po_id="PO-1")
    builder.invoice("I-2", MONITORS, invoice_date=date(2026, 1, 20))
    assert match_records(builder.data).invoices["I-2"].po_id is None


def test_unknown_reference_stays_unlinked(builder):
    builder.po("PO-1", MONITORS).invoice("I-1", MIXED, po_id="PO-999")
    result = match_records(builder.data)
    assert result.invoices["I-1"].po_id is None
    assert not any(link.source_type == "invoice" for link in result.links)


def test_lines_match_by_sku_then_by_description(builder):
    builder.po("PO-1", MIXED)
    builder.invoice(
        "I-1",
        [("", "Keyboard, wireless", 5, 4500), ("MON-24", "anything", 20, 18000)],
        po_id="PO-1",
    )
    lines = match_records(builder.data).invoices["I-1"].line_matches
    assert [(m.po_line.line_no, m.method) for m in lines] == [(2, "description"), (1, "sku")]
    assert lines[1].confidence == 1.0
    assert lines[0].confidence < 1.0


def test_unrelated_line_is_left_unmatched(builder):
    builder.po("PO-1", MONITORS)
    builder.invoice("I-1", [("", "Ergonomic Office Chair", 1, 21500)], po_id="PO-1")
    (line,) = match_records(builder.data).invoices["I-1"].line_matches
    assert line.po_line is None


def test_each_po_line_is_used_once(builder):
    builder.po("PO-1", MONITORS)
    builder.invoice("I-1", MONITORS + MONITORS, po_id="PO-1")
    data = builder.data
    matched = match_lines(data.invoice_lines["I-1"], data.po_lines["PO-1"], 0.6)
    assert [m.po_line is not None for m in matched] == [True, False]
