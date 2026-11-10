"""Record bundles: what a model is shown when it reviews one invoice.

Building a bundle is retrieval, not detection. It uses only identifiers,
vendor ids and dates, and makes no judgement about whether anything is wrong:

* the invoice, its lines and its payments;
* the vendor record the invoice names;
* the purchase order the invoice references (formatting differences in the
  reference are ignored). If the reference is blank or unknown, the vendor's
  most recent purchase orders dated on or before the invoice;
* amendments and goods receipts for those purchase orders;
* other invoices that carry the same PO reference, or come from the same
  vendor record within the date window.

The ids of every record included are returned so a run can log exactly what
the model could see.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.schemas.records import Dataset, Invoice
from app.services.money import from_minor
from app.services.normalize import normalize_identifier


@dataclass
class Bundle:
    invoice_id: str
    payload: dict
    record_ids: dict[str, set[str]] = field(default_factory=dict)

    def add(self, record_type: str, record_id: str) -> None:
        self.record_ids.setdefault(record_type, set()).add(record_id)

    def contains(self, record_type: str, record_id: str) -> bool:
        return record_id in self.record_ids.get(record_type, set())

    def record_count(self) -> int:
        return sum(len(ids) for ids in self.record_ids.values())


class BundleBuilder:
    def __init__(
        self,
        data: Dataset,
        *,
        max_candidate_pos: int = 6,
        max_other_invoices: int = 8,
        window_days: int = 60,
    ) -> None:
        self.data = data
        self.max_candidate_pos = max_candidate_pos
        self.max_other_invoices = max_other_invoices
        self.window_days = window_days
        self._po_by_reference: dict[str, list[str]] = {}
        for po_id in data.purchase_orders:
            self._po_by_reference.setdefault(normalize_identifier(po_id), []).append(po_id)
        self._receipts_by_po: dict[str, list[str]] = {}
        for receipt in data.goods_receipts.values():
            self._receipts_by_po.setdefault(receipt.po_id, []).append(receipt.receipt_id)

    def _money(self, minor: int, currency: str) -> str:
        return str(from_minor(minor, currency))

    def _referenced_pos(self, invoice: Invoice) -> list[str]:
        if not invoice.po_id:
            return []
        if invoice.po_id in self.data.purchase_orders:
            return [invoice.po_id]
        return self._po_by_reference.get(normalize_identifier(invoice.po_id), [])

    def _candidate_pos(self, invoice: Invoice) -> list[str]:
        candidates = [
            po
            for po in self.data.purchase_orders.values()
            if po.vendor_id == invoice.vendor_id and po.order_date <= invoice.invoice_date
        ]
        candidates.sort(key=lambda po: (po.order_date, po.po_id), reverse=True)
        return [po.po_id for po in candidates[: self.max_candidate_pos]]

    def _purchase_order(self, bundle: Bundle, po_id: str, referenced: bool) -> dict:
        po = self.data.purchase_orders[po_id]
        bundle.add("purchase_order", po_id)
        lines = []
        for line in self.data.po_lines.get(po_id, []):
            line_id = f"{po_id}#{line.line_no}"
            bundle.add("po_line", line_id)
            lines.append({
                "id": line_id, "sku": line.sku, "description": line.description,
                "quantity": str(line.quantity),
                "unit_price": self._money(line.unit_price_minor, po.currency),
            })
        amendments = []
        for amendment in self.data.po_amendments.get(po_id, []):
            bundle.add("po_amendment", amendment.amendment_id)
            amendments.append({
                "id": amendment.amendment_id,
                "po_line_id": f"{po_id}#{amendment.line_no}",
                "new_unit_price": self._money(amendment.new_unit_price_minor, po.currency),
                "effective_date": amendment.effective_date.isoformat(),
            })
        receipts = []
        for receipt_id in sorted(self._receipts_by_po.get(po_id, [])):
            receipt = self.data.goods_receipts[receipt_id]
            bundle.add("goods_receipt", receipt_id)
            receipt_lines = []
            for line in self.data.receipt_lines.get(receipt_id, []):
                line_id = f"{receipt_id}#{line.po_line_no}"
                bundle.add("receipt_line", line_id)
                receipt_lines.append({
                    "id": line_id, "po_line_id": f"{po_id}#{line.po_line_no}",
                    "quantity_received": str(line.quantity_received),
                })
            receipts.append({
                "id": receipt_id, "receipt_date": receipt.receipt_date.isoformat(),
                "lines": receipt_lines,
            })
        return {
            "id": po_id, "vendor_id": po.vendor_id, "order_date": po.order_date.isoformat(),
            "currency": po.currency, "referenced_by_this_invoice": referenced,
            "lines": lines, "amendments": amendments, "goods_receipts": receipts,
        }

    def _other_invoices(self, invoice: Invoice) -> list[Invoice]:
        reference = normalize_identifier(invoice.po_id)
        related = []
        for other in self.data.invoices.values():
            if other.invoice_id == invoice.invoice_id:
                continue
            gap = abs((other.invoice_date - invoice.invoice_date).days)
            same_po = bool(reference) and normalize_identifier(other.po_id) == reference
            same_vendor = other.vendor_id == invoice.vendor_id and gap <= self.window_days
            if same_po or same_vendor:
                related.append((not same_po, gap, other.invoice_id, other))
        related.sort(key=lambda item: item[:3])
        return [item[3] for item in related[: self.max_other_invoices]]

    def _invoice(self, bundle: Bundle, invoice: Invoice, *, main: bool) -> dict:
        bundle.add("invoice", invoice.invoice_id)
        lines = []
        for line in self.data.invoice_lines.get(invoice.invoice_id, []):
            line_id = f"{invoice.invoice_id}#{line.line_no}"
            bundle.add("invoice_line", line_id)
            entry = {
                "id": line_id, "sku": line.sku, "description": line.description,
                "quantity": str(line.quantity),
                "unit_price": self._money(line.unit_price_minor, invoice.currency),
            }
            if main:
                entry["line_total"] = self._money(line.line_total_minor, invoice.currency)
            lines.append(entry)
        payload = {
            "id": invoice.invoice_id, "invoice_number": invoice.invoice_number,
            "vendor_id": invoice.vendor_id, "vendor_name": invoice.vendor_name,
            "po_id": invoice.po_id, "invoice_date": invoice.invoice_date.isoformat(),
            "currency": invoice.currency,
            "total": self._money(invoice.total_minor, invoice.currency),
            "lines": lines,
        }
        if main:
            payload["subtotal"] = self._money(invoice.subtotal_minor, invoice.currency)
            payload["tax"] = self._money(invoice.tax_minor, invoice.currency)
            payload["notes"] = invoice.notes
        return payload

    def build(self, invoice_id: str) -> Bundle:
        invoice = self.data.invoices[invoice_id]
        bundle = Bundle(invoice_id=invoice_id, payload={})
        payload: dict = {"invoice_under_review": self._invoice(bundle, invoice, main=True)}

        vendors = {invoice.vendor_id}
        payments = []
        for payment in self.data.payments.get(invoice_id, []):
            bundle.add("payment", payment.payment_id)
            payments.append({
                "id": payment.payment_id, "payment_date": payment.payment_date.isoformat(),
                "currency": payment.currency,
                "amount": self._money(payment.amount_minor, payment.currency),
            })
        payload["payments_for_this_invoice"] = payments

        referenced = self._referenced_pos(invoice)
        po_ids = referenced or self._candidate_pos(invoice)
        payload["po_reference_found"] = bool(referenced)
        payload["purchase_orders"] = [
            self._purchase_order(bundle, po_id, po_id in referenced) for po_id in po_ids
        ]
        vendors.update(self.data.purchase_orders[po_id].vendor_id for po_id in po_ids)

        others = self._other_invoices(invoice)
        payload["other_invoices"] = [self._invoice(bundle, other, main=False) for other in others]
        vendors.update(other.vendor_id for other in others)

        payload["vendors_on_file"] = []
        for vendor_id in sorted(vendors):
            vendor = self.data.vendors.get(vendor_id)
            if vendor is not None:
                bundle.add("vendor", vendor_id)
                payload["vendors_on_file"].append({"id": vendor_id, "name": vendor.name})
        bundle.payload = payload
        return bundle
