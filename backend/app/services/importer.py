"""CSV import with schema validation.

Bad rows are reported as issues and skipped; they never abort the import and
are never silently repaired.
"""

from __future__ import annotations

import csv
import hashlib
import io
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

from pydantic import ValidationError

from app.schemas.findings import ImportIssue, ImportRun
from app.schemas.records import (
    Dataset,
    GoodsReceipt,
    Invoice,
    InvoiceLine,
    Payment,
    POAmendment,
    POLine,
    PurchaseOrder,
    ReceiptLine,
    Vendor,
)
from app.services.money import MoneyError, parse_currency, parse_decimal, parse_money

Row = dict[str, str]

# File name -> (required columns, optional columns). Order is the import order:
# parents are loaded before the lines that refer to them.
FILE_COLUMNS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "vendors.csv": (("vendor_id", "name"), ()),
    "purchase_orders.csv": (("po_id", "vendor_id", "order_date", "currency"), ("vendor_name",)),
    "po_lines.csv": (("po_id", "line_no", "quantity", "unit_price"), ("sku", "description")),
    "po_amendments.csv": (
        ("amendment_id", "po_id", "line_no", "new_unit_price", "effective_date"),
        ("reference",),
    ),
    "goods_receipts.csv": (("receipt_id", "po_id", "receipt_date"), ()),
    "receipt_lines.csv": (
        ("receipt_id", "po_line_no", "quantity_received"),
        ("sku", "description"),
    ),
    "invoices.csv": (
        (
            "invoice_id", "invoice_number", "vendor_id", "invoice_date", "currency",
            "subtotal", "tax", "total",
        ),
        ("vendor_name", "po_id", "notes"),
    ),
    "invoice_lines.csv": (
        ("invoice_id", "line_no", "quantity", "unit_price", "line_total"),
        ("sku", "description"),
    ),
    "payments.csv": (("payment_id", "invoice_id", "payment_date", "currency", "amount"), ()),
}

OPTIONAL_FILES = {"po_amendments.csv"}


class RowError(ValueError):
    """A row that cannot be imported, with a message for the reviewer."""


@dataclass
class ImportResult:
    dataset: Dataset
    run: ImportRun
    issues: list[ImportIssue]


def _parse_date(raw: str, field: str) -> date:
    try:
        return date.fromisoformat(raw.strip())
    except ValueError:
        raise RowError(f"{field}: {raw!r} is not a YYYY-MM-DD date") from None


def _parse_int(raw: str, field: str) -> int:
    text = raw.strip()
    if not text.isdigit():
        raise RowError(f"{field}: {raw!r} is not a whole number")
    return int(text)


def _parse_quantity(raw: str, field: str) -> Decimal:
    return parse_decimal(raw, field=field)


def _checksum(files: Mapping[str, bytes]) -> str:
    digest = hashlib.sha256()
    for name in sorted(files):
        if name in FILE_COLUMNS:
            digest.update(name.encode())
            digest.update(b"\0")
            digest.update(hashlib.sha256(files[name]).digest())
    return digest.hexdigest()


class _Importer:
    def __init__(self, files: Mapping[str, bytes]) -> None:
        self.files = files
        self.data = Dataset()
        self.issues: list[ImportIssue] = []
        self.fatal = False

    # -- plumbing ---------------------------------------------------------

    def _rows(self, name: str) -> list[tuple[int, Row]]:
        required, optional = FILE_COLUMNS[name]
        if name not in self.files:
            if name not in OPTIONAL_FILES:
                self.fatal = True
                self.issues.append(ImportIssue(file=name, message="file is missing"))
            return []
        try:
            text = self.files[name].decode("utf-8-sig")
        except UnicodeDecodeError:
            self.fatal = True
            self.issues.append(ImportIssue(file=name, message="file is not valid UTF-8"))
            return []
        reader = csv.DictReader(io.StringIO(text, newline=""))
        header = [h.strip() for h in (reader.fieldnames or [])]
        missing = [c for c in required if c not in header]
        if missing:
            self.fatal = True
            self.issues.append(
                ImportIssue(file=name, message=f"missing required column(s): {', '.join(missing)}")
            )
            return []
        unknown = [c for c in header if c not in required and c not in optional]
        if unknown:
            self.issues.append(
                ImportIssue(file=name, message=f"ignored unknown column(s): {', '.join(unknown)}")
            )
        rows: list[tuple[int, Row]] = []
        for raw in reader:
            line = reader.line_num
            if None in raw:
                self.issues.append(
                    ImportIssue(file=name, row=line, message="row has more fields than the header")
                )
                continue
            if any(v is None for v in raw.values()):
                self.issues.append(
                    ImportIssue(file=name, row=line, message="row has fewer fields than the header")
                )
                continue
            row = {k.strip(): v.strip() for k, v in raw.items()}
            if not any(row.values()):
                continue
            for column in optional:
                row.setdefault(column, "")
            rows.append((line, row))
        return rows

    def _load(self, name: str, build: Callable[[Row], None]) -> None:
        for line, row in self._rows(name):
            try:
                build(row)
            except ValidationError as exc:
                parts = [
                    f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()
                ]
                self.issues.append(ImportIssue(file=name, row=line, message="; ".join(parts)))
            except (RowError, MoneyError) as exc:
                self.issues.append(ImportIssue(file=name, row=line, message=str(exc)))

    # -- one builder per file --------------------------------------------

    def _vendor(self, row: Row) -> None:
        vendor = Vendor(vendor_id=row["vendor_id"], name=row["name"])
        if vendor.vendor_id in self.data.vendors:
            raise RowError(f"duplicate vendor_id {vendor.vendor_id!r}")
        self.data.vendors[vendor.vendor_id] = vendor

    def _purchase_order(self, row: Row) -> None:
        po = PurchaseOrder(
            po_id=row["po_id"],
            vendor_id=row["vendor_id"],
            vendor_name=row["vendor_name"],
            order_date=_parse_date(row["order_date"], "order_date"),
            currency=parse_currency(row["currency"]),
        )
        if po.po_id in self.data.purchase_orders:
            raise RowError(f"duplicate po_id {po.po_id!r}")
        if po.vendor_id not in self.data.vendors:
            raise RowError(f"unknown vendor_id {po.vendor_id!r}")
        self.data.purchase_orders[po.po_id] = po

    def _po_line(self, row: Row) -> None:
        po = self.data.purchase_orders.get(row["po_id"])
        if po is None:
            raise RowError(f"unknown po_id {row['po_id']!r}")
        line = POLine(
            po_id=po.po_id,
            line_no=_parse_int(row["line_no"], "line_no"),
            sku=row["sku"],
            description=row["description"],
            quantity=_parse_quantity(row["quantity"], "quantity"),
            unit_price_minor=parse_money(row["unit_price"], po.currency, field="unit_price"),
        )
        lines = self.data.po_lines.setdefault(po.po_id, [])
        if any(existing.line_no == line.line_no for existing in lines):
            raise RowError(f"duplicate line_no {line.line_no} for po_id {po.po_id!r}")
        lines.append(line)

    def _po_amendment(self, row: Row) -> None:
        po = self.data.purchase_orders.get(row["po_id"])
        if po is None:
            raise RowError(f"unknown po_id {row['po_id']!r}")
        amendment = POAmendment(
            amendment_id=row["amendment_id"],
            po_id=po.po_id,
            line_no=_parse_int(row["line_no"], "line_no"),
            new_unit_price_minor=parse_money(
                row["new_unit_price"], po.currency, field="new_unit_price"
            ),
            effective_date=_parse_date(row["effective_date"], "effective_date"),
            reference=row["reference"],
        )
        if not any(
            line.line_no == amendment.line_no for line in self.data.po_lines.get(po.po_id, [])
        ):
            raise RowError(f"po_id {po.po_id!r} has no line_no {amendment.line_no}")
        self.data.po_amendments.setdefault(po.po_id, []).append(amendment)

    def _goods_receipt(self, row: Row) -> None:
        receipt = GoodsReceipt(
            receipt_id=row["receipt_id"],
            po_id=row["po_id"],
            receipt_date=_parse_date(row["receipt_date"], "receipt_date"),
        )
        if receipt.receipt_id in self.data.goods_receipts:
            raise RowError(f"duplicate receipt_id {receipt.receipt_id!r}")
        if receipt.po_id not in self.data.purchase_orders:
            raise RowError(f"unknown po_id {receipt.po_id!r}")
        self.data.goods_receipts[receipt.receipt_id] = receipt

    def _receipt_line(self, row: Row) -> None:
        if row["receipt_id"] not in self.data.goods_receipts:
            raise RowError(f"unknown receipt_id {row['receipt_id']!r}")
        line = ReceiptLine(
            receipt_id=row["receipt_id"],
            po_line_no=_parse_int(row["po_line_no"], "po_line_no"),
            sku=row["sku"],
            description=row["description"],
            quantity_received=_parse_quantity(row["quantity_received"], "quantity_received"),
        )
        self.data.receipt_lines.setdefault(line.receipt_id, []).append(line)

    def _invoice(self, row: Row) -> None:
        currency = parse_currency(row["currency"])
        invoice = Invoice(
            invoice_id=row["invoice_id"],
            invoice_number=row["invoice_number"],
            vendor_id=row["vendor_id"],
            vendor_name=row["vendor_name"],
            po_id=row["po_id"],
            invoice_date=_parse_date(row["invoice_date"], "invoice_date"),
            currency=currency,
            subtotal_minor=parse_money(row["subtotal"], currency, field="subtotal"),
            tax_minor=parse_money(row["tax"], currency, field="tax"),
            total_minor=parse_money(row["total"], currency, field="total"),
            notes=row["notes"],
        )
        if invoice.invoice_id in self.data.invoices:
            raise RowError(f"duplicate invoice_id {invoice.invoice_id!r}")
        if invoice.vendor_id not in self.data.vendors:
            raise RowError(f"unknown vendor_id {invoice.vendor_id!r}")
        self.data.invoices[invoice.invoice_id] = invoice

    def _invoice_line(self, row: Row) -> None:
        invoice = self.data.invoices.get(row["invoice_id"])
        if invoice is None:
            raise RowError(f"unknown invoice_id {row['invoice_id']!r}")
        line = InvoiceLine(
            invoice_id=invoice.invoice_id,
            line_no=_parse_int(row["line_no"], "line_no"),
            sku=row["sku"],
            description=row["description"],
            quantity=_parse_quantity(row["quantity"], "quantity"),
            unit_price_minor=parse_money(row["unit_price"], invoice.currency, field="unit_price"),
            line_total_minor=parse_money(row["line_total"], invoice.currency, field="line_total"),
        )
        lines = self.data.invoice_lines.setdefault(invoice.invoice_id, [])
        if any(existing.line_no == line.line_no for existing in lines):
            raise RowError(f"duplicate line_no {line.line_no} for invoice_id {invoice.invoice_id!r}")
        lines.append(line)

    def _payment(self, row: Row) -> None:
        currency = parse_currency(row["currency"])
        payment = Payment(
            payment_id=row["payment_id"],
            invoice_id=row["invoice_id"],
            payment_date=_parse_date(row["payment_date"], "payment_date"),
            currency=currency,
            amount_minor=parse_money(row["amount"], currency, field="amount"),
        )
        if payment.invoice_id not in self.data.invoices:
            raise RowError(f"unknown invoice_id {payment.invoice_id!r}")
        existing = self.data.payments.setdefault(payment.invoice_id, [])
        if any(p.payment_id == payment.payment_id for p in existing):
            raise RowError(f"duplicate payment_id {payment.payment_id!r}")
        existing.append(payment)

    def run(self) -> None:
        self._load("vendors.csv", self._vendor)
        self._load("purchase_orders.csv", self._purchase_order)
        self._load("po_lines.csv", self._po_line)
        self._load("po_amendments.csv", self._po_amendment)
        self._load("goods_receipts.csv", self._goods_receipt)
        self._load("receipt_lines.csv", self._receipt_line)
        self._load("invoices.csv", self._invoice)
        self._load("invoice_lines.csv", self._invoice_line)
        self._load("payments.csv", self._payment)
        for lines in self.data.po_lines.values():
            lines.sort(key=lambda line: line.line_no)
        for lines in self.data.invoice_lines.values():
            lines.sort(key=lambda line: line.line_no)


def import_files(files: Mapping[str, bytes], source: str) -> ImportResult:
    """Import a set of CSV files given as ``{file name: raw bytes}``."""
    importer = _Importer(files)
    importer.run()
    checksum = _checksum(files)
    rejected = any(issue.row is not None for issue in importer.issues)
    status = (
        "failed" if importer.fatal else "completed_with_issues" if rejected else "completed"
    )
    run = ImportRun(
        run_id=f"run-{checksum[:12]}",
        source=source,
        checksum=checksum,
        imported_at=datetime.now(UTC),
        status=status,
        record_counts=importer.data.record_counts(),
        issue_count=len(importer.issues),
    )
    return ImportResult(dataset=importer.data, run=run, issues=importer.issues)


def import_directory(path: str | Path) -> ImportResult:
    directory = Path(path)
    if not directory.is_dir():
        raise FileNotFoundError(f"{directory} is not a directory")
    files = {
        name: (directory / name).read_bytes()
        for name in FILE_COLUMNS
        if (directory / name).is_file()
    }
    return import_files(files, source=str(directory))
