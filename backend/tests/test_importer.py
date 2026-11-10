from app.services.importer import FILE_COLUMNS, import_directory, import_files
from tests.conftest import DEMO_DATASET

INVOICE_HEADER = (
    "invoice_id,invoice_number,vendor_id,vendor_name,po_id,invoice_date,currency,"
    "subtotal,tax,total,notes\n"
)


def _demo_files() -> dict[str, bytes]:
    return {
        name: (DEMO_DATASET / name).read_bytes()
        for name in FILE_COLUMNS
        if (DEMO_DATASET / name).is_file()
    }


def _csv(*lines: str) -> bytes:
    return ("\n".join(lines) + "\n").encode()


def test_demo_dataset_imports_cleanly():
    result = import_directory(DEMO_DATASET)
    assert result.issues == []
    assert result.run.status == "completed"
    assert result.run.record_counts["invoices"] == 120
    # Every invoice has at least one line.
    assert set(result.dataset.invoice_lines) == set(result.dataset.invoices)


def test_money_is_stored_as_integer_minor_units():
    result = import_directory(DEMO_DATASET)
    invoice = next(iter(result.dataset.invoices.values()))
    assert isinstance(invoice.total_minor, int)
    line = result.dataset.invoice_lines[invoice.invoice_id][0]
    assert isinstance(line.unit_price_minor, int)


def test_checksum_is_stable_and_content_sensitive():
    files = _demo_files()
    first = import_files(files, "a")
    second = import_files(files, "b")
    assert first.run.checksum == second.run.checksum
    assert first.run.run_id == second.run.run_id
    files["payments.csv"] += b"\n"
    assert import_files(files, "c").run.checksum != first.run.checksum


def test_malformed_rows_are_reported_and_skipped():
    files = {
        "vendors.csv": _csv("vendor_id,name", "V1,Acme", "V1,Acme Again", ",Nameless"),
        "purchase_orders.csv": _csv(
            "po_id,vendor_id,vendor_name,order_date,currency",
            "PO-1,V1,Acme,2026-01-05,USD",
            "PO-2,V1,Acme,05/01/2026,USD",  # bad date
            "PO-3,V9,Ghost,2026-01-05,USD",  # unknown vendor
            "PO-4,V1,Acme,2026-01-05,XXX",  # unsupported currency
        ),
        "po_lines.csv": _csv(
            "po_id,line_no,sku,description,quantity,unit_price",
            "PO-1,1,A,Widget,10,5.00",
            "PO-1,2,B,Gadget,10,5.001",  # too many decimals
            "PO-1,3,C,Gizmo,0,5.00",  # zero quantity
            "PO-9,1,A,Widget,10,5.00",  # orphan line
        ),
        "goods_receipts.csv": _csv("receipt_id,po_id,receipt_date", "GR-1,PO-1,2026-01-10"),
        "receipt_lines.csv": _csv(
            "receipt_id,po_line_no,sku,description,quantity_received", "GR-1,1,A,Widget,10"
        ),
        "invoices.csv": (
            INVOICE_HEADER
            + "I-1,INV-1,V1,Acme,PO-1,2026-01-15,USD,50.00,0.00,50.00,\n"
            + 'I-2,INV-2,V1,Acme,PO-1,2026-01-15,USD,"1,000.00",0.00,1000.00,\n'  # separator
            + "I-3,INV-3,V1,Acme,PO-1,2026-01-15,USD,50.00,0.00\n"  # short row
        ).encode(),
        "invoice_lines.csv": _csv(
            "invoice_id,line_no,sku,description,quantity,unit_price,line_total",
            "I-1,1,A,Widget,10,5.00,50.00",
        ),
        "payments.csv": _csv(
            "payment_id,invoice_id,payment_date,currency,amount",
            "P-1,I-1,2026-02-01,USD,50.00",
            "P-2,I-404,2026-02-01,USD,50.00",  # unknown invoice
        ),
    }
    result = import_files(files, "test")
    data = result.dataset

    assert list(data.vendors) == ["V1"]
    assert list(data.purchase_orders) == ["PO-1"]
    assert [line.line_no for line in data.po_lines["PO-1"]] == [1]
    assert list(data.invoices) == ["I-1"]
    assert [p.payment_id for p in data.payments["I-1"]] == ["P-1"]
    assert result.run.status == "completed_with_issues"

    by_location = {(issue.file, issue.row): issue.message for issue in result.issues}
    assert "duplicate vendor_id" in by_location[("vendors.csv", 3)]
    assert "vendor_id" in by_location[("vendors.csv", 4)]
    assert "YYYY-MM-DD" in by_location[("purchase_orders.csv", 3)]
    assert "unknown vendor_id" in by_location[("purchase_orders.csv", 4)]
    assert "unsupported currency" in by_location[("purchase_orders.csv", 5)]
    assert "decimal places" in by_location[("po_lines.csv", 3)]
    assert "quantity" in by_location[("po_lines.csv", 4)]
    assert "unknown po_id" in by_location[("po_lines.csv", 5)]
    assert "not a plain decimal" in by_location[("invoices.csv", 3)]
    assert "fewer fields" in by_location[("invoices.csv", 4)]
    assert "unknown invoice_id" in by_location[("payments.csv", 3)]
    assert len(result.issues) == 11


def test_missing_file_and_missing_column_fail_the_import():
    files = _demo_files()
    del files["payments.csv"]
    files["vendors.csv"] = b"vendor_id\nV1\n"
    result = import_files(files, "test")
    assert result.run.status == "failed"
    messages = {(issue.file, issue.message) for issue in result.issues if issue.row is None}
    assert ("payments.csv", "file is missing") in messages
    assert ("vendors.csv", "missing required column(s): name") in messages


def test_amendments_file_is_optional():
    files = _demo_files()
    files.pop("po_amendments.csv", None)
    assert all(i.file != "po_amendments.csv" for i in import_files(files, "test").issues)
