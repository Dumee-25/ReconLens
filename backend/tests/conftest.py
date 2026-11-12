"""Shared test helpers: a small builder for in-memory datasets."""

from __future__ import annotations

import importlib.util
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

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
from app.services.money import extend

REPO_ROOT = Path(__file__).resolve().parents[2]
DEMO_DATASET = REPO_ROOT / "datasets" / "samples" / "demo"

# A line is (sku, description, quantity, unit price in minor units).
Line = tuple[str, str, int, int]


class DatasetBuilder:
    def __init__(self) -> None:
        self.data = Dataset()
        self.vendor("V1", "Acme Supply Ltd")

    def vendor(self, vendor_id: str, name: str) -> DatasetBuilder:
        self.data.vendors[vendor_id] = Vendor(vendor_id=vendor_id, name=name)
        return self

    def po(
        self,
        po_id: str,
        lines: list[Line],
        *,
        vendor_id: str = "V1",
        order_date: date = date(2026, 1, 5),
        currency: str = "USD",
    ) -> DatasetBuilder:
        self.data.purchase_orders[po_id] = PurchaseOrder(
            po_id=po_id, vendor_id=vendor_id, order_date=order_date, currency=currency
        )
        self.data.po_lines[po_id] = [
            POLine(
                po_id=po_id, line_no=n, sku=sku, description=description,
                quantity=Decimal(quantity), unit_price_minor=price,
            )
            for n, (sku, description, quantity, price) in enumerate(lines, start=1)
        ]
        return self

    def amendment(
        self, amendment_id: str, po_id: str, line_no: int, price: int, effective: date
    ) -> DatasetBuilder:
        self.data.po_amendments.setdefault(po_id, []).append(
            POAmendment(
                amendment_id=amendment_id, po_id=po_id, line_no=line_no,
                new_unit_price_minor=price, effective_date=effective,
            )
        )
        return self

    def receipt(
        self,
        receipt_id: str,
        po_id: str,
        quantities: dict[int, int],
        *,
        receipt_date: date = date(2026, 1, 12),
    ) -> DatasetBuilder:
        self.data.goods_receipts[receipt_id] = GoodsReceipt(
            receipt_id=receipt_id, po_id=po_id, receipt_date=receipt_date
        )
        self.data.receipt_lines[receipt_id] = [
            ReceiptLine(receipt_id=receipt_id, po_line_no=n, quantity_received=Decimal(q))
            for n, q in quantities.items()
        ]
        return self

    def invoice(
        self,
        invoice_id: str,
        lines: list[Line],
        *,
        number: str | None = None,
        vendor_id: str = "V1",
        vendor_name: str = "",
        po_id: str = "",
        invoice_date: date = date(2026, 1, 15),
        currency: str = "USD",
        tax: int = 0,
        subtotal: int | None = None,
        total: int | None = None,
        line_totals: dict[int, int] | None = None,
    ) -> DatasetBuilder:
        built = []
        for n, (sku, description, quantity, price) in enumerate(lines, start=1):
            line_total = extend(Decimal(quantity), price)
            if line_totals and n in line_totals:
                line_total = line_totals[n]
            built.append(
                InvoiceLine(
                    invoice_id=invoice_id, line_no=n, sku=sku, description=description,
                    quantity=Decimal(quantity), unit_price_minor=price,
                    line_total_minor=line_total,
                )
            )
        computed_subtotal = sum(line.line_total_minor for line in built)
        subtotal = computed_subtotal if subtotal is None else subtotal
        self.data.invoices[invoice_id] = Invoice(
            invoice_id=invoice_id,
            invoice_number=number or f"INV-{invoice_id}",
            vendor_id=vendor_id,
            vendor_name=vendor_name,
            po_id=po_id,
            invoice_date=invoice_date,
            currency=currency,
            subtotal_minor=subtotal,
            tax_minor=tax,
            total_minor=subtotal + tax if total is None else total,
        )
        self.data.invoice_lines[invoice_id] = built
        return self

    def payment(
        self, payment_id: str, invoice_id: str, amount: int, *, currency: str = "USD"
    ) -> DatasetBuilder:
        self.data.payments.setdefault(invoice_id, []).append(
            Payment(
                payment_id=payment_id, invoice_id=invoice_id,
                payment_date=date(2026, 2, 1), currency=currency, amount_minor=amount,
            )
        )
        return self

    def reconciled(self, suffix: str, lines: list[Line], **invoice_kwargs) -> DatasetBuilder:
        """Add a PO, a full receipt, a matching invoice and a full payment."""
        po_id, invoice_id = f"PO-{suffix}", f"I-{suffix}"
        self.po(po_id, lines)
        self.receipt(f"GR-{suffix}", po_id, {n: q for n, (_, _, q, _) in enumerate(lines, 1)})
        self.invoice(invoice_id, lines, po_id=po_id, **invoice_kwargs)
        self.payment(f"PAY-{suffix}", invoice_id, self.data.invoices[invoice_id].total_minor)
        return self


@pytest.fixture
def builder() -> DatasetBuilder:
    return DatasetBuilder()


@pytest.fixture(scope="session")
def generator_module():
    """The dataset generator, loaded from datasets/generator (it is not a package)."""
    path = REPO_ROOT / "datasets" / "generator" / "generate.py"
    spec = importlib.util.spec_from_file_location("reconlens_generate", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(autouse=True)
def isolated_state(tmp_path, monkeypatch):
    """Each test gets its own database and its own empty results folder."""
    from app.database import session as db

    monkeypatch.setenv("RECONLENS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("RECONLENS_RESULTS_DIR", str(tmp_path / "published"))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    db.reset_engine()
    yield
    db.reset_engine()
