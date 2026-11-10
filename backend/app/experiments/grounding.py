"""Check that the evidence a finding cites really exists in the source data.

A citation is grounded when the record exists, the field exists on that kind
of record, and the cited value is the value actually stored. This is the part
of "explanation quality" that code can decide; whether the reasoning built on
the evidence is sound is a separate question.

Record identifiers:

    invoice, purchase_order, goods_receipt, payment, vendor, po_amendment
        the record's own id
    invoice_line     "<invoice_id>#<line_no>"
    po_line          "<po_id>#<line_no>"
    receipt_line     "<receipt_id>#<po_line_no>"
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from decimal import Decimal, InvalidOperation

from app.schemas.findings import EvidenceField
from app.schemas.records import Dataset
from app.services.money import format_money, from_minor

# record type -> {cited field name: (attribute on the record, is it money?)}
FIELDS: dict[str, dict[str, tuple[str, bool]]] = {
    "invoice": {
        "invoice_number": ("invoice_number", False),
        "vendor_id": ("vendor_id", False),
        "vendor_name": ("vendor_name", False),
        "po_id": ("po_id", False),
        "invoice_date": ("invoice_date", False),
        "currency": ("currency", False),
        "subtotal": ("subtotal_minor", True),
        "tax": ("tax_minor", True),
        "total": ("total_minor", True),
        "notes": ("notes", False),
    },
    "invoice_line": {
        "sku": ("sku", False),
        "description": ("description", False),
        "quantity": ("quantity", False),
        "unit_price": ("unit_price_minor", True),
        "line_total": ("line_total_minor", True),
    },
    "purchase_order": {
        "vendor_id": ("vendor_id", False),
        "vendor_name": ("vendor_name", False),
        "order_date": ("order_date", False),
        "currency": ("currency", False),
    },
    "po_line": {
        "sku": ("sku", False),
        "description": ("description", False),
        "quantity": ("quantity", False),
        "unit_price": ("unit_price_minor", True),
    },
    "po_amendment": {
        "line_no": ("line_no", False),
        "new_unit_price": ("new_unit_price_minor", True),
        "effective_date": ("effective_date", False),
        "reference": ("reference", False),
    },
    "goods_receipt": {
        "po_id": ("po_id", False),
        "receipt_date": ("receipt_date", False),
    },
    "receipt_line": {
        "sku": ("sku", False),
        "description": ("description", False),
        "quantity_received": ("quantity_received", False),
    },
    "payment": {
        "invoice_id": ("invoice_id", False),
        "payment_date": ("payment_date", False),
        "currency": ("currency", False),
        "amount": ("amount_minor", True),
    },
    "vendor": {"name": ("name", False)},
}

_BLANK = {"", "(blank)"}


def _split_line_id(record_id: str) -> tuple[str, int] | None:
    parent, separator, number = record_id.rpartition("#")
    if not separator or not number.isdigit():
        return None
    return parent, int(number)


class EvidenceIndex:
    """Looks up the record, and its currency, behind a citation."""

    def __init__(self, data: Dataset) -> None:
        self.data = data
        self._payments = {p.payment_id: p for group in data.payments.values() for p in group}
        self._amendments = {
            a.amendment_id: a for group in data.po_amendments.values() for a in group
        }
        self._lookups: dict[str, Callable[[str], tuple[object, str | None] | None]] = {
            "invoice": self._invoice,
            "invoice_line": self._invoice_line,
            "purchase_order": self._purchase_order,
            "po_line": self._po_line,
            "po_amendment": self._po_amendment,
            "goods_receipt": self._goods_receipt,
            "receipt_line": self._receipt_line,
            "payment": self._payment,
            "vendor": self._vendor,
        }

    # Each lookup returns (record, currency of its money fields) or None.

    def _invoice(self, record_id: str):
        invoice = self.data.invoices.get(record_id)
        return (invoice, invoice.currency) if invoice else None

    def _invoice_line(self, record_id: str):
        parts = _split_line_id(record_id)
        invoice = self.data.invoices.get(parts[0]) if parts else None
        if invoice is None:
            return None
        for line in self.data.invoice_lines.get(invoice.invoice_id, []):
            if line.line_no == parts[1]:
                return line, invoice.currency
        return None

    def _purchase_order(self, record_id: str):
        po = self.data.purchase_orders.get(record_id)
        return (po, po.currency) if po else None

    def _po_line(self, record_id: str):
        parts = _split_line_id(record_id)
        po = self.data.purchase_orders.get(parts[0]) if parts else None
        if po is None:
            return None
        for line in self.data.po_lines.get(po.po_id, []):
            if line.line_no == parts[1]:
                return line, po.currency
        return None

    def _po_amendment(self, record_id: str):
        amendment = self._amendments.get(record_id)
        if amendment is None:
            return None
        return amendment, self.data.purchase_orders[amendment.po_id].currency

    def _goods_receipt(self, record_id: str):
        receipt = self.data.goods_receipts.get(record_id)
        return (receipt, None) if receipt else None

    def _receipt_line(self, record_id: str):
        parts = _split_line_id(record_id)
        if parts is None:
            return None
        for line in self.data.receipt_lines.get(parts[0], []):
            if line.po_line_no == parts[1]:
                return line, None
        return None

    def _payment(self, record_id: str):
        payment = self._payments.get(record_id)
        return (payment, payment.currency) if payment else None

    def _vendor(self, record_id: str):
        vendor = self.data.vendors.get(record_id)
        return (vendor, None) if vendor else None

    # -- reading ----------------------------------------------------------

    def value(self, record_type: str, record_id: str, field: str) -> str:
        """The stored value of a field, formatted the way findings cite it."""
        record, currency = self._lookups[record_type](record_id)
        attribute, is_money = FIELDS[record_type][field]
        actual = getattr(record, attribute)
        if is_money and currency:
            return format_money(actual, currency)
        if isinstance(actual, date):
            return actual.isoformat()
        return str(actual) if str(actual) != "" else "(blank)"

    # -- checking ---------------------------------------------------------

    def problem(self, evidence: EvidenceField) -> str | None:
        """Return why a citation is not grounded, or None if it is."""
        where = f"{evidence.record_type} {evidence.record_id!r}"
        fields = FIELDS.get(evidence.record_type)
        if fields is None:
            return f"unknown record type {evidence.record_type!r}"
        found = self._lookups[evidence.record_type](evidence.record_id)
        if found is None:
            return f"{where} does not exist"
        if evidence.field not in fields:
            return f"{evidence.record_type} has no field {evidence.field!r}"
        record, currency = found
        attribute, is_money = fields[evidence.field]
        actual = getattr(record, attribute)
        if not _matches(evidence.value, actual, currency if is_money else None):
            shown = format_money(actual, currency) if is_money and currency else actual
            return f"{where} {evidence.field} is {shown!r}, not {evidence.value!r}"
        return None


def _matches(cited: str, actual: object, currency: str | None) -> bool:
    cited = cited.strip()
    if currency is not None:
        assert isinstance(actual, int)
        plain = from_minor(actual, currency)
        if cited == format_money(actual, currency):
            return True
        bare = cited.removeprefix(currency).strip().replace(",", "")
        try:
            return Decimal(bare) == plain
        except InvalidOperation:
            return False
    if isinstance(actual, Decimal):
        try:
            return Decimal(cited) == actual
        except InvalidOperation:
            return False
    if isinstance(actual, date):
        return cited == actual.isoformat()
    text = str(actual)
    if text == "":
        return cited in _BLANK
    return cited == text
