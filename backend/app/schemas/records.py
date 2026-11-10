"""Typed source records.

Monetary fields end in ``_minor`` and hold integer minor units of the
record's currency. Quantities are ``Decimal``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from pydantic import BaseModel, ConfigDict, Field


class Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", str_strip_whitespace=True)


class Vendor(Record):
    vendor_id: str = Field(min_length=1)
    name: str = Field(min_length=1)


class PurchaseOrder(Record):
    po_id: str = Field(min_length=1)
    vendor_id: str = Field(min_length=1)
    vendor_name: str = ""
    order_date: date
    currency: str


class POLine(Record):
    po_id: str = Field(min_length=1)
    line_no: int = Field(ge=1)
    sku: str = ""
    description: str = ""
    quantity: Decimal = Field(gt=0)
    unit_price_minor: int = Field(ge=0)


class POAmendment(Record):
    """An approved change to the unit price of one PO line."""

    amendment_id: str = Field(min_length=1)
    po_id: str = Field(min_length=1)
    line_no: int = Field(ge=1)
    new_unit_price_minor: int = Field(ge=0)
    effective_date: date
    reference: str = ""


class GoodsReceipt(Record):
    receipt_id: str = Field(min_length=1)
    po_id: str = Field(min_length=1)
    receipt_date: date


class ReceiptLine(Record):
    receipt_id: str = Field(min_length=1)
    po_line_no: int = Field(ge=1)
    sku: str = ""
    description: str = ""
    quantity_received: Decimal = Field(ge=0)


class Invoice(Record):
    invoice_id: str = Field(min_length=1)
    invoice_number: str = Field(min_length=1)
    vendor_id: str = Field(min_length=1)
    vendor_name: str = ""
    po_id: str = ""
    invoice_date: date
    currency: str
    subtotal_minor: int
    tax_minor: int
    total_minor: int
    notes: str = ""


class InvoiceLine(Record):
    invoice_id: str = Field(min_length=1)
    line_no: int = Field(ge=1)
    sku: str = ""
    description: str = ""
    quantity: Decimal = Field(gt=0)
    unit_price_minor: int = Field(ge=0)
    line_total_minor: int


class Payment(Record):
    payment_id: str = Field(min_length=1)
    invoice_id: str = Field(min_length=1)
    payment_date: date
    currency: str
    amount_minor: int


@dataclass
class Dataset:
    """All records from one import, indexed for lookup."""

    vendors: dict[str, Vendor] = field(default_factory=dict)
    purchase_orders: dict[str, PurchaseOrder] = field(default_factory=dict)
    po_lines: dict[str, list[POLine]] = field(default_factory=dict)
    po_amendments: dict[str, list[POAmendment]] = field(default_factory=dict)
    goods_receipts: dict[str, GoodsReceipt] = field(default_factory=dict)
    receipt_lines: dict[str, list[ReceiptLine]] = field(default_factory=dict)
    invoices: dict[str, Invoice] = field(default_factory=dict)
    invoice_lines: dict[str, list[InvoiceLine]] = field(default_factory=dict)
    payments: dict[str, list[Payment]] = field(default_factory=dict)

    def record_counts(self) -> dict[str, int]:
        return {
            "vendors": len(self.vendors),
            "purchase_orders": len(self.purchase_orders),
            "po_lines": sum(len(v) for v in self.po_lines.values()),
            "po_amendments": sum(len(v) for v in self.po_amendments.values()),
            "goods_receipts": len(self.goods_receipts),
            "receipt_lines": sum(len(v) for v in self.receipt_lines.values()),
            "invoices": len(self.invoices),
            "invoice_lines": sum(len(v) for v in self.invoice_lines.values()),
            "payments": sum(len(v) for v in self.payments.values()),
        }
