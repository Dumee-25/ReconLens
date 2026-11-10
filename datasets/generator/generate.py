"""Seeded synthetic data generator for ReconLens.

Writes invoices, purchase orders, goods receipts and payments as CSV, plus a
``labels.csv`` holding the ground truth for every invoice. The same seed and
arguments always produce byte-identical files.

    python datasets/generator/generate.py --seed 42 --invoices 1000 --out datasets/generated/v1
    python datasets/generator/generate.py --seed 7 --invoices 60 --single --out datasets/samples/demo

Standard library only, and deliberately independent of the backend: the
detectors must not share code with the thing that plants the anomalies.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import random
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

GENERATOR_VERSION = "1.0.0"
CURRENCY = "USD"
FIRST_ORDER_DATE = date(2026, 1, 5)
ORDER_WINDOW_DAYS = 240

# Share of invoices per scenario. "clean" takes whatever is left.
# Valid scenarios look unusual but are legitimate; they test false positives.
VALID_SCENARIOS: dict[str, float] = {
    "split_delivery": 0.03,
    "partial_payments": 0.03,
    "recurring_same_amount": 0.02,
    "vendor_name_format_variant": 0.03,
    "description_variant": 0.03,
    "po_reference_format_variant": 0.02,
    "po_reference_omitted": 0.02,
    "contract_amendment": 0.02,
}
# Anomaly scenario -> (share, ground-truth category).
ANOMALY_SCENARIOS: dict[str, tuple[float, str]] = {
    "duplicate_invoice": (0.025, "duplicate_invoice"),
    "near_duplicate": (0.02, "near_duplicate"),
    "near_duplicate_no_po_ref": (0.005, "near_duplicate"),
    "price_mismatch": (0.03, "price_mismatch"),
    "price_mismatch_no_sku": (0.01, "price_mismatch"),
    "price_before_amendment": (0.005, "price_mismatch"),
    "quantity_mismatch": (0.03, "quantity_mismatch"),
    "payment_overpaid": (0.02, "payment_mismatch"),
    "payment_underpaid": (0.01, "payment_mismatch"),
    "missing_po": (0.025, "missing_po"),
    "total_inconsistency": (0.025, "total_inconsistency"),
    "supplier_misspelled": (0.02, "supplier_inconsistency"),
}
# Scenarios that produce two invoices per case.
TWO_INVOICE_SCENARIOS = {
    "recurring_same_amount", "duplicate_invoice", "near_duplicate", "near_duplicate_no_po_ref",
}

VENDOR_NAMES = [
    "Northwind Office Supply Ltd", "Harbor Industrial Tools Inc", "Blue Ridge Packaging Co",
    "Summit Electrical Corporation", "Lakeside Paper Company", "Granite Peak Logistics LLC",
    "Redwood Furniture Ltd", "Atlas Networking Inc", "Meridian Safety Products Co",
    "Cascade Cleaning Supplies LLC", "Pioneer Print & Label Ltd", "Sterling Computer Systems Inc",
    "Evergreen Facilities Services Corp", "Ironbridge Hardware Ltd", "Clearwater Stationery Co",
    "Brightline Audio Visual Inc", "Keystone Storage Solutions LLC", "Falcon Courier Services Ltd",
    "Oakmont Workplace Interiors Inc", "Silverline Cabling Corp", "Horizon Data Products Ltd",
    "Maple Leaf Janitorial Co", "Copperfield Electronics Inc", "Westbrook Business Machines Ltd",
    "Anchor Point Shipping Supplies Co", "Riverbend Technology Partners LLC",
    "Stonegate Office Furniture Corp", "Beacon Hill Paper & Print Ltd",
    "Thornbury Power Systems Inc", "Kingfisher Workwear Company",
    "Ashford Laboratory Supplies Ltd", "Bellweather Telecom Inc",
    "Crestview Catering Equipment Co", "Dunmore Tool & Die Corp",
    "Elmhurst Display Systems Ltd", "Foxglove Marketing Print Inc",
]

# (sku, description, reworded description, base unit price in cents)
CATALOG = [
    ("MON-24-DL", "Dell 24in Monitor", "Monitor, 24-inch Dell", 18000),
    ("KBD-WL-LG", "Logitech Wireless Keyboard", "Wireless Keyboard - Logitech", 4500),
    ("MSE-WL-LG", "Logitech Wireless Mouse", "Mouse, wireless (Logitech)", 2500),
    ("PPR-A4-500", "A4 Copy Paper 500 Sheets", "Copy paper A4, 500-sheet ream", 650),
    ("TNR-HP-26A", "HP 26A Toner Cartridge Black", "Toner cartridge HP 26A (blk)", 9800),
    ("CHR-ERG-01", "Ergonomic Office Chair", "Office chair, ergonomic", 21500),
    ("DSK-STD-16", "Standing Desk 160cm", "160 cm standing desk", 48900),
    ("CBL-HDMI-2M", "HDMI Cable 2m", "2 metre HDMI cable", 1200),
    ("USB-HUB-7P", "USB Hub 7 Port", "7-port USB hub", 3400),
    ("LAP-14-LN", "Lenovo 14in Laptop", "Laptop 14 inch - Lenovo", 89900),
    ("DOC-USBC-01", "USB-C Docking Station", "Docking station (USB-C)", 15900),
    ("HDS-NC-JB", "Jabra Noise Cancelling Headset", "Headset, noise cancelling, Jabra", 12900),
    ("WBC-1080", "1080p Webcam", "Webcam 1080p HD", 5900),
    ("SSD-1TB-SM", "Samsung 1TB SSD", "SSD 1 TB Samsung", 10900),
    ("RTR-WF6-01", "WiFi 6 Router", "Router - WiFi 6", 17900),
    ("SWT-24P-GB", "24 Port Gigabit Switch", "Gigabit switch, 24-port", 23900),
    ("PRN-LJ-M4", "LaserJet Printer M404", "Printer LaserJet M404", 32900),
    ("LBL-TH-4X6", "Thermal Labels 4x6 Roll", "4x6 thermal label roll", 1800),
    ("BOX-CRD-M", "Cardboard Box Medium 25 Pack", "Medium cardboard boxes (25 pk)", 3200),
    ("TAPE-PK-48", "Packing Tape 48mm 6 Pack", "48 mm packing tape, 6 pack", 1500),
    ("GLV-NIT-L", "Nitrile Gloves Large Box", "Box nitrile gloves (large)", 1400),
    ("CLN-MP-5L", "Multi Purpose Cleaner 5L", "5 litre multi-purpose cleaner", 2200),
    ("BAT-AA-24", "AA Batteries 24 Pack", "Batteries AA (24 pack)", 1600),
    ("PEN-BP-50", "Ballpoint Pens Blue 50 Pack", "Blue ballpoint pens, 50 pk", 900),
    ("NTB-A5-10", "A5 Notebooks 10 Pack", "Notebooks A5 (10 pack)", 2400),
    ("WBD-180", "Whiteboard 180x120cm", "180 x 120 cm whiteboard", 13900),
    ("PRJ-4K-EP", "Epson 4K Projector", "Projector, Epson 4K", 119900),
    ("UPS-1500", "UPS Battery Backup 1500VA", "1500 VA UPS battery backup", 21900),
    ("SRV-RK-42", "42U Server Rack", "Server rack 42U", 74900),
    ("LCK-CBL-01", "Laptop Cable Lock", "Cable lock for laptop", 2900),
]
ALT_DESCRIPTION = {sku: alt for sku, _, alt, _ in CATALOG}

SUFFIX_SWAPS = {
    "Ltd": "Limited", "Inc": "Incorporated", "Co": "Company", "Company": "Co.",
    "Corp": "Corporation", "Corporation": "Corp.",
}
LEGAL_SUFFIXES = set(SUFFIX_SWAPS) | {"LLC"}

FILES: dict[str, list[str]] = {
    "vendors.csv": ["vendor_id", "name"],
    "purchase_orders.csv": ["po_id", "vendor_id", "vendor_name", "order_date", "currency"],
    "po_lines.csv": ["po_id", "line_no", "sku", "description", "quantity", "unit_price"],
    "po_amendments.csv": [
        "amendment_id", "po_id", "line_no", "new_unit_price", "effective_date", "reference",
    ],
    "goods_receipts.csv": ["receipt_id", "po_id", "receipt_date"],
    "receipt_lines.csv": ["receipt_id", "po_line_no", "sku", "description", "quantity_received"],
    "invoices.csv": [
        "invoice_id", "invoice_number", "vendor_id", "vendor_name", "po_id", "invoice_date",
        "currency", "subtotal", "tax", "total", "notes",
    ],
    "invoice_lines.csv": [
        "invoice_id", "line_no", "sku", "description", "quantity", "unit_price", "line_total",
    ],
    "payments.csv": ["payment_id", "invoice_id", "payment_date", "currency", "amount"],
    "labels.csv": [
        "invoice_id", "scenario", "is_anomaly", "category", "amount", "currency",
        "related_record_ids", "expected_evidence",
    ],
}


def money(cents: int) -> str:
    sign = "-" if cents < 0 else ""
    cents = abs(cents)
    return f"{sign}{cents // 100}.{cents % 100:02d}"


def tax_on(subtotal: int, rate_pct: int) -> int:
    return (subtotal * rate_pct + 50) // 100


@dataclass
class Case:
    """One purchase-to-pay story: a PO, its receipts, invoices and payments.

    Amounts are kept as integer cents until the files are written.
    """

    scenario: str
    vendor_id: str
    vendor_name: str
    tax_rate: int
    po: dict | None = None
    extra_pos: list[dict] = field(default_factory=list)
    po_lines: list[dict] = field(default_factory=list)
    amendments: list[dict] = field(default_factory=list)
    receipts: list[dict] = field(default_factory=list)
    receipt_lines: list[dict] = field(default_factory=list)
    invoices: list[dict] = field(default_factory=list)
    invoice_lines: list[dict] = field(default_factory=list)
    payments: list[dict] = field(default_factory=list)
    labels: list[dict] = field(default_factory=list)

    def lines_of(self, invoice: dict) -> list[dict]:
        return [ln for ln in self.invoice_lines if ln["invoice_id"] == invoice["invoice_id"]]

    def payments_of(self, invoice: dict) -> list[dict]:
        return [p for p in self.payments if p["invoice_id"] == invoice["invoice_id"]]


class Generator:
    def __init__(self, seed: int) -> None:
        self.rng = random.Random(seed)
        self.vendors = [(f"V-{i:03d}", name) for i, name in enumerate(VENDOR_NAMES, start=1)]
        self.invoice_numbers = {
            vendor_id: self.rng.randrange(1000, 9000) for vendor_id, _ in self.vendors
        }
        self.sequence: Counter[str] = Counter()

    # -- identifiers ------------------------------------------------------

    def _next(self, prefix: str) -> str:
        self.sequence[prefix] += 1
        return f"{prefix}-{self.sequence[prefix]:06d}"

    def _invoice_number(self, vendor_id: str) -> str:
        self.invoice_numbers[vendor_id] += 1
        return f"INV-{self.invoice_numbers[vendor_id]:05d}"

    # -- building blocks --------------------------------------------------

    def _recompute(self, case: Case, invoice: dict) -> None:
        """Make an invoice arithmetically consistent with its lines."""
        lines = case.lines_of(invoice)
        for line in lines:
            line["line_total"] = line["quantity"] * line["unit_price"]
        invoice["subtotal"] = sum(line["line_total"] for line in lines)
        invoice["tax"] = tax_on(invoice["subtotal"], case.tax_rate)
        invoice["total"] = invoice["subtotal"] + invoice["tax"]

    def _pay(self, case: Case, invoice: dict, amount: int, days_after: int | None = None) -> dict:
        if days_after is None:
            days_after = self.rng.randrange(10, 46)
        payment = {
            "payment_id": self._next("TMPPAY"),
            "invoice_id": invoice["invoice_id"],
            "payment_date": invoice["invoice_date"] + timedelta(days=days_after),
            "currency": CURRENCY,
            "amount": amount,
        }
        case.payments.append(payment)
        return payment

    def _repay_in_full(self, case: Case, invoice: dict) -> None:
        """After totals change, make existing payments match the new total."""
        payments = case.payments_of(invoice)
        if payments:
            for extra in payments[1:]:
                case.payments.remove(extra)
            payments[0]["amount"] = invoice["total"]

    def _base(
        self,
        scenario: str,
        *,
        min_qty: int = 1,
        always_paid: bool = False,
        vendor: tuple[str, str] | None = None,
        items: list[tuple[str, str, int, int]] | None = None,
        order_date: date | None = None,
    ) -> Case:
        """A fully reconciled case: PO, one full receipt, one invoice, one payment."""
        rng = self.rng
        vendor_id, vendor_name = vendor or rng.choice(self.vendors)
        case = Case(scenario, vendor_id, vendor_name, tax_rate=rng.choice([0, 5, 8, 10]))
        if items is None:
            items = []
            for sku, description, _, base_price in rng.sample(CATALOG, rng.randrange(1, 5)):
                price = max(1, round(base_price * rng.uniform(0.9, 1.1)))
                items.append((sku, description, rng.randrange(min_qty, 41), price))
        if order_date is None:
            order_date = FIRST_ORDER_DATE + timedelta(days=rng.randrange(ORDER_WINDOW_DAYS))

        po_id = self._next("PO")
        case.po = {
            "po_id": po_id, "vendor_id": vendor_id, "vendor_name": vendor_name,
            "order_date": order_date, "currency": CURRENCY,
        }
        receipt_id = self._next("GR")
        receipt_date = order_date + timedelta(days=rng.randrange(3, 21))
        case.receipts.append({"receipt_id": receipt_id, "po_id": po_id, "receipt_date": receipt_date})
        invoice = {
            "invoice_id": self._next("TMPINV"),
            "invoice_number": self._invoice_number(vendor_id),
            "vendor_id": vendor_id, "vendor_name": vendor_name, "po_id": po_id,
            "invoice_date": receipt_date + timedelta(days=rng.randrange(1, 11)),
            "currency": CURRENCY, "subtotal": 0, "tax": 0, "total": 0, "notes": "",
        }
        case.invoices.append(invoice)
        for line_no, (sku, description, quantity, price) in enumerate(items, start=1):
            case.po_lines.append({
                "po_id": po_id, "line_no": line_no, "sku": sku, "description": description,
                "quantity": quantity, "unit_price": price,
            })
            case.receipt_lines.append({
                "receipt_id": receipt_id, "po_line_no": line_no, "sku": sku,
                "description": description, "quantity_received": quantity,
            })
            case.invoice_lines.append({
                "invoice_id": invoice["invoice_id"], "line_no": line_no, "sku": sku,
                "description": description, "quantity": quantity, "unit_price": price,
                "line_total": 0,
            })
        self._recompute(case, invoice)
        if always_paid or rng.random() < 0.85:
            self._pay(case, invoice, invoice["total"])
        return case

    def _label(
        self,
        case: Case,
        invoice: dict,
        *,
        scenario: str | None = None,
        category: str = "none",
        amount: int | None = None,
        related: list[str] | None = None,
        evidence: list[str] | None = None,
    ) -> None:
        case.labels.append({
            "invoice_id": invoice["invoice_id"],
            "scenario": scenario or case.scenario,
            "is_anomaly": "true" if category != "none" else "false",
            "category": category,
            "amount": amount,
            "currency": CURRENCY,
            "related_record_ids": related or [],
            "expected_evidence": evidence or [],
        })

    def _copy_invoice(self, case: Case, original: dict, *, days_later: int) -> dict:
        copy = dict(original)
        copy["invoice_id"] = self._next("TMPINV")
        copy["invoice_date"] = original["invoice_date"] + timedelta(days=days_later)
        case.invoices.append(copy)
        for line in case.lines_of(original):
            case.invoice_lines.append({**line, "invoice_id": copy["invoice_id"]})
        return copy

    def _use_reworded_descriptions(self, case: Case, invoice: dict) -> None:
        for line in case.lines_of(invoice):
            line["description"] = ALT_DESCRIPTION[line["sku"]]
            line["sku"] = ""

    def _raise_price(self, case: Case, invoice: dict) -> tuple[dict, int]:
        """Raise one invoice line's unit price by 3-15%. Returns (line, increase)."""
        line = self.rng.choice(case.lines_of(invoice))
        increase = max(1, round(line["unit_price"] * self.rng.uniform(0.03, 0.15)))
        line["unit_price"] += increase
        self._recompute(case, invoice)
        self._repay_in_full(case, invoice)
        return line, increase

    def _add_amendment(self, case: Case, line: dict, effective: date) -> dict:
        amendment = {
            "amendment_id": self._next("AMD"),
            "po_id": case.po["po_id"],
            "line_no": line["line_no"],
            "new_unit_price": line["unit_price"],
            "effective_date": effective,
            "reference": f"Contract change CC-{self.rng.randrange(1000, 9999)}",
        }
        case.amendments.append(amendment)
        return amendment

    # -- text variants ----------------------------------------------------

    def _format_variant(self, name: str) -> str:
        """Same vendor name, different formatting. Not a discrepancy."""
        words = name.split()
        options = [name.upper()]
        if words[-1] in SUFFIX_SWAPS:
            options.append(" ".join([*words[:-1], SUFFIX_SWAPS[words[-1]]]))
        if words[-1] in LEGAL_SUFFIXES:
            options.append(f"{' '.join(words[:-1])}, {words[-1]}.")
        if "&" in words:
            options.append(name.replace("&", "and"))
        return self.rng.choice([o for o in options if o != name])

    def _typo(self, name: str) -> str:
        """Misspell one word of a vendor name."""
        rng = self.rng
        words = name.split()
        candidates = [
            i for i, w in enumerate(words) if len(w) >= 5 and w not in LEGAL_SUFFIXES and w.isalpha()
        ]
        index = rng.choice(candidates)
        word = words[index]
        while True:
            pos = rng.randrange(1, len(word) - 1)
            kind = rng.choice(["swap", "drop", "double"])
            if kind == "swap":
                changed = word[:pos] + word[pos + 1] + word[pos] + word[pos + 2:]
            elif kind == "drop":
                changed = word[:pos] + word[pos + 1:]
            else:
                changed = word[:pos] + word[pos] + word[pos:]
            if changed != word:
                break
        words[index] = changed
        return " ".join(words)

    def _po_reference_variant(self, po_id: str) -> str:
        digits = po_id.split("-")[1]
        return self.rng.choice([
            f"PO{digits}", f"po-{digits}", f"PO {int(digits)}", f"PO#{digits}", f"P.O. {digits}",
        ])

    def _invoice_number_variant(self, number: str) -> str:
        digits = number.split("-")[1]
        return self.rng.choice([
            f"{number}-A", f"INV{digits}", f"{number}/1", f"INV-{int(digits)}R", f"IN-{digits}",
        ])

    # -- scenarios --------------------------------------------------------

    def build(self, scenario: str) -> Case:
        return getattr(self, f"_scenario_{scenario}")()

    def _scenario_clean(self) -> Case:
        case = self._base("clean")
        self._label(case, case.invoices[0])
        return case

    def _scenario_split_delivery(self) -> Case:
        case = self._base("split_delivery", min_qty=2)
        first = case.receipts[0]
        second = {
            "receipt_id": self._next("GR"), "po_id": first["po_id"],
            "receipt_date": first["receipt_date"] + timedelta(days=self.rng.randrange(1, 6)),
        }
        case.receipts.append(second)
        # The invoice follows the last delivery.
        invoice = case.invoices[0]
        shift = (second["receipt_date"] - first["receipt_date"]).days
        invoice["invoice_date"] += timedelta(days=shift)
        for payment in case.payments:
            payment["payment_date"] += timedelta(days=shift)
        for line in list(case.receipt_lines):
            quantity = line["quantity_received"]
            part = self.rng.randrange(1, quantity)
            line["quantity_received"] = part
            case.receipt_lines.append({
                **line, "receipt_id": second["receipt_id"], "quantity_received": quantity - part,
            })
        self._label(case, invoice)
        return case

    def _scenario_partial_payments(self) -> Case:
        case = self._base("partial_payments", always_paid=True)
        invoice = case.invoices[0]
        first = case.payments[0]
        first["amount"] = invoice["total"] * self.rng.randrange(30, 71) // 100
        self._pay(case, invoice, invoice["total"] - first["amount"], self.rng.randrange(46, 75))
        self._label(case, invoice)
        return case

    def _scenario_recurring_same_amount(self) -> Case:
        """Two separate orders for the same goods at the same price, a month apart."""
        case = self._base("recurring_same_amount")
        items = [
            (ln["sku"], ln["description"], ln["quantity"], ln["unit_price"]) for ln in case.po_lines
        ]
        repeat = self._base(
            "recurring_same_amount",
            vendor=(case.vendor_id, case.vendor_name),
            items=items,
            order_date=case.po["order_date"] + timedelta(days=self.rng.randrange(28, 32)),
        )
        repeat.tax_rate = case.tax_rate
        self._recompute(repeat, repeat.invoices[0])
        self._repay_in_full(repeat, repeat.invoices[0])
        self._label(case, case.invoices[0])
        self._label(repeat, repeat.invoices[0])
        # Keep both orders together so they land in the same split.
        merged = Case(case.scenario, case.vendor_id, case.vendor_name, case.tax_rate)
        merged.po = case.po
        merged.po_lines = case.po_lines + repeat.po_lines
        merged.receipts = case.receipts + repeat.receipts
        merged.receipt_lines = case.receipt_lines + repeat.receipt_lines
        merged.invoices = case.invoices + repeat.invoices
        merged.invoice_lines = case.invoice_lines + repeat.invoice_lines
        merged.payments = case.payments + repeat.payments
        merged.labels = case.labels + repeat.labels
        merged.extra_pos = [repeat.po]
        return merged

    def _scenario_vendor_name_format_variant(self) -> Case:
        case = self._base("vendor_name_format_variant")
        invoice = case.invoices[0]
        invoice["vendor_name"] = self._format_variant(case.vendor_name)
        self._label(case, invoice)
        return case

    def _scenario_description_variant(self) -> Case:
        case = self._base("description_variant")
        self._use_reworded_descriptions(case, case.invoices[0])
        self._label(case, case.invoices[0])
        return case

    def _scenario_po_reference_format_variant(self) -> Case:
        case = self._base("po_reference_format_variant")
        invoice = case.invoices[0]
        invoice["po_id"] = self._po_reference_variant(invoice["po_id"])
        self._label(case, invoice)
        return case

    def _scenario_po_reference_omitted(self) -> Case:
        case = self._base("po_reference_omitted")
        case.invoices[0]["po_id"] = ""
        self._label(case, case.invoices[0])
        return case

    def _scenario_contract_amendment(self) -> Case:
        """Price rises under an amendment that is in force by the invoice date."""
        case = self._base("contract_amendment")
        invoice = case.invoices[0]
        line, _ = self._raise_price(case, invoice)
        span = (invoice["invoice_date"] - case.po["order_date"]).days
        effective = case.po["order_date"] + timedelta(days=self.rng.randrange(1, span + 1))
        self._add_amendment(case, line, effective)
        self._label(case, invoice)
        return case

    def _duplicate(self, scenario: str, category: str, *, alter_number: bool, drop_po: bool) -> Case:
        case = self._base(scenario)
        original = case.invoices[0]
        copy = self._copy_invoice(case, original, days_later=self.rng.randrange(2, 26))
        if alter_number:
            copy["invoice_number"] = self._invoice_number_variant(original["invoice_number"])
        if drop_po:
            copy["po_id"] = ""
        if self.rng.random() < 0.5:
            self._pay(case, copy, copy["total"])
        self._label(case, original, scenario=f"{scenario}_original")
        evidence = ["invoice.invoice_number", "invoice.vendor_id", "invoice.total"]
        self._label(
            case, copy, category=category, amount=copy["total"],
            related=[original["invoice_id"]], evidence=evidence,
        )
        return case

    def _scenario_duplicate_invoice(self) -> Case:
        return self._duplicate(
            "duplicate_invoice", "duplicate_invoice", alter_number=False, drop_po=False
        )

    def _scenario_near_duplicate(self) -> Case:
        return self._duplicate("near_duplicate", "near_duplicate", alter_number=True, drop_po=False)

    def _scenario_near_duplicate_no_po_ref(self) -> Case:
        return self._duplicate(
            "near_duplicate_no_po_ref", "near_duplicate", alter_number=True, drop_po=True
        )

    def _price_mismatch(self, scenario: str, *, reword: bool) -> Case:
        case = self._base(scenario)
        invoice = case.invoices[0]
        line, increase = self._raise_price(case, invoice)
        if reword:
            self._use_reworded_descriptions(case, invoice)
        self._label(
            case, invoice, category="price_mismatch", amount=increase * line["quantity"],
            related=[case.po["po_id"]], evidence=["invoice_line.unit_price", "po_line.unit_price"],
        )
        return case

    def _scenario_price_mismatch(self) -> Case:
        return self._price_mismatch("price_mismatch", reword=False)

    def _scenario_price_mismatch_no_sku(self) -> Case:
        return self._price_mismatch("price_mismatch_no_sku", reword=True)

    def _scenario_price_before_amendment(self) -> Case:
        """The new price is billed before its amendment takes effect."""
        case = self._base("price_before_amendment")
        invoice = case.invoices[0]
        line, increase = self._raise_price(case, invoice)
        effective = invoice["invoice_date"] + timedelta(days=self.rng.randrange(5, 31))
        amendment = self._add_amendment(case, line, effective)
        self._label(
            case, invoice, category="price_mismatch", amount=increase * line["quantity"],
            related=[case.po["po_id"], amendment["amendment_id"]],
            evidence=[
                "invoice_line.unit_price", "po_line.unit_price", "po_amendment.effective_date",
            ],
        )
        return case

    def _scenario_quantity_mismatch(self) -> Case:
        case = self._base("quantity_mismatch", min_qty=2)
        invoice = case.invoices[0]
        receipt_line = self.rng.choice(case.receipt_lines)
        quantity = receipt_line["quantity_received"]
        shortfall = self.rng.randrange(1, max(2, quantity // 3 + 1))
        receipt_line["quantity_received"] = quantity - shortfall
        billed = next(
            ln for ln in case.invoice_lines if ln["line_no"] == receipt_line["po_line_no"]
        )
        self._label(
            case, invoice, category="quantity_mismatch", amount=shortfall * billed["unit_price"],
            related=[case.po["po_id"], case.receipts[0]["receipt_id"]],
            evidence=["invoice_line.quantity", "receipt_line.quantity_received"],
        )
        return case

    def _scenario_payment_overpaid(self) -> Case:
        case = self._base("payment_overpaid", always_paid=True)
        invoice = case.invoices[0]
        if self.rng.random() < 0.5:
            # Paid twice.
            self._pay(case, invoice, invoice["total"], self.rng.randrange(46, 75))
            excess = invoice["total"]
        else:
            excess = self.rng.randrange(500, 50001)
            case.payments[0]["amount"] += excess
        self._label(
            case, invoice, category="payment_mismatch", amount=excess,
            related=[p["payment_id"] for p in case.payments],
            evidence=["payment.amount", "invoice.total"],
        )
        return case

    def _scenario_payment_underpaid(self) -> Case:
        case = self._base("payment_underpaid", always_paid=True)
        invoice = case.invoices[0]
        short = max(1, invoice["total"] * self.rng.randrange(5, 41) // 100)
        case.payments[0]["amount"] -= short
        self._label(
            case, invoice, category="payment_mismatch", amount=short,
            related=[p["payment_id"] for p in case.payments],
            evidence=["payment.amount", "invoice.total"],
        )
        return case

    def _scenario_missing_po(self) -> Case:
        case = self._base("missing_po")
        invoice = case.invoices[0]
        # Nothing was ordered or received: remove the PO and its receipt.
        case.po, case.po_lines, case.receipts, case.receipt_lines = None, [], [], []
        if self.rng.random() < 0.7:
            invoice["po_id"] = ""
        else:
            invoice["po_id"] = f"PO-9{self.rng.randrange(10000, 99999)}"
        self._label(
            case, invoice, category="missing_po", amount=invoice["total"],
            evidence=["invoice.po_id"],
        )
        return case

    def _scenario_total_inconsistency(self) -> Case:
        case = self._base("total_inconsistency")
        invoice = case.invoices[0]
        delta = self.rng.randrange(100, 20001)
        if self.rng.random() < 0.5:
            # The stated total is not subtotal + tax.
            if self.rng.random() < 0.3 and invoice["total"] > delta:
                invoice["total"] -= delta
            else:
                invoice["total"] += delta
            evidence = ["invoice.subtotal", "invoice.tax", "invoice.total"]
        else:
            # One line total is not quantity x unit price; the rest follows from it.
            line = self.rng.choice(case.lines_of(invoice))
            line["line_total"] += delta
            invoice["subtotal"] = sum(ln["line_total"] for ln in case.lines_of(invoice))
            invoice["tax"] = tax_on(invoice["subtotal"], case.tax_rate)
            invoice["total"] = invoice["subtotal"] + invoice["tax"]
            evidence = ["invoice_line.quantity", "invoice_line.unit_price", "invoice_line.line_total"]
        self._repay_in_full(case, invoice)
        self._label(
            case, invoice, category="total_inconsistency", amount=delta, evidence=evidence
        )
        return case

    def _scenario_supplier_misspelled(self) -> Case:
        case = self._base("supplier_misspelled")
        invoice = case.invoices[0]
        invoice["vendor_name"] = self._typo(case.vendor_name)
        self._label(
            case, invoice, category="supplier_inconsistency",
            evidence=["invoice.vendor_name", "vendor.name"],
        )
        return case

    # -- whole dataset ----------------------------------------------------

    def generate(self, n_invoices: int) -> list[Case]:
        plan: list[str] = []
        used = 0
        shares = {**VALID_SCENARIOS, **{k: v[0] for k, v in ANOMALY_SCENARIOS.items()}}
        for scenario, share in shares.items():
            per_case = 2 if scenario in TWO_INVOICE_SCENARIOS else 1
            cases = max(1, round(share * n_invoices / per_case))
            plan += [scenario] * cases
            used += cases * per_case
        if used >= n_invoices:
            raise ValueError(f"--invoices must be larger than {used} to fit every scenario")
        plan += ["clean"] * (n_invoices - used)
        self.rng.shuffle(plan)
        cases = [self.build(scenario) for scenario in plan]
        self._assign_final_ids(cases)
        return cases

    def _assign_final_ids(self, cases: list[Case]) -> None:
        """Number invoices and payments by date, as a ledger would.

        Otherwise a planted duplicate would always sit right next to its
        original in ID order, which no real system guarantees.
        """
        invoices = sorted(
            (inv for case in cases for inv in case.invoices),
            key=lambda inv: (inv["invoice_date"], inv["invoice_id"]),
        )
        invoice_ids = {
            inv["invoice_id"]: f"I-{n:06d}" for n, inv in enumerate(invoices, start=1)
        }
        payments = sorted(
            (p for case in cases for p in case.payments),
            key=lambda p: (p["payment_date"], p["payment_id"]),
        )
        payment_ids = {p["payment_id"]: f"PAY-{n:06d}" for n, p in enumerate(payments, start=1)}
        renames = {**invoice_ids, **payment_ids}
        for case in cases:
            for row in (*case.invoices, *case.invoice_lines):
                row["invoice_id"] = invoice_ids[row["invoice_id"]]
            for payment in case.payments:
                payment["payment_id"] = payment_ids[payment["payment_id"]]
                payment["invoice_id"] = invoice_ids[payment["invoice_id"]]
            for label in case.labels:
                label["invoice_id"] = invoice_ids[label["invoice_id"]]
                label["related_record_ids"] = [
                    renames.get(r, r) for r in label["related_record_ids"]
                ]


def split_cases(cases: list[Case], dev_fraction: float) -> tuple[list[Case], list[Case]]:
    """Stratified split: each scenario is divided in the same proportion."""
    by_scenario: dict[str, list[Case]] = {}
    for case in cases:
        by_scenario.setdefault(case.scenario, []).append(case)
    dev: list[Case] = []
    test: list[Case] = []
    for group in by_scenario.values():
        cut = round(len(group) * dev_fraction)
        if len(group) >= 2:
            cut = min(max(cut, 1), len(group) - 1)
        dev += group[:cut]
        test += group[cut:]
    return dev, test


def _rows(cases: list[Case], vendors: list[tuple[str, str]]) -> dict[str, list[dict]]:
    rows: dict[str, list[dict]] = {name: [] for name in FILES}
    rows["vendors.csv"] = [{"vendor_id": vid, "name": name} for vid, name in vendors]
    for case in cases:
        for po in [case.po, *case.extra_pos]:
            if po is not None:
                rows["purchase_orders.csv"].append(po)
        rows["po_lines.csv"] += [
            {**ln, "unit_price": money(ln["unit_price"])} for ln in case.po_lines
        ]
        rows["po_amendments.csv"] += [
            {**a, "new_unit_price": money(a["new_unit_price"])} for a in case.amendments
        ]
        rows["goods_receipts.csv"] += case.receipts
        rows["receipt_lines.csv"] += case.receipt_lines
        rows["invoices.csv"] += [
            {
                **inv, "subtotal": money(inv["subtotal"]), "tax": money(inv["tax"]),
                "total": money(inv["total"]),
            }
            for inv in case.invoices
        ]
        rows["invoice_lines.csv"] += [
            {
                **ln, "unit_price": money(ln["unit_price"]),
                "line_total": money(ln["line_total"]),
            }
            for ln in case.invoice_lines
        ]
        rows["payments.csv"] += [{**p, "amount": money(p["amount"])} for p in case.payments]
        rows["labels.csv"] += [
            {
                **label,
                "amount": "" if label["amount"] is None else money(label["amount"]),
                "related_record_ids": ";".join(label["related_record_ids"]),
                "expected_evidence": ";".join(label["expected_evidence"]),
            }
            for label in case.labels
        ]
    sort_keys = {
        "purchase_orders.csv": ("po_id",),
        "po_lines.csv": ("po_id", "line_no"),
        "po_amendments.csv": ("amendment_id",),
        "goods_receipts.csv": ("receipt_id",),
        "receipt_lines.csv": ("receipt_id", "po_line_no"),
        "invoices.csv": ("invoice_id",),
        "invoice_lines.csv": ("invoice_id", "line_no"),
        "payments.csv": ("payment_id",),
        "labels.csv": ("invoice_id",),
    }
    for name, keys in sort_keys.items():
        rows[name].sort(key=lambda row, keys=keys: tuple(row[k] for k in keys))
    return rows


def write_dataset(out_dir: Path, cases: list[Case], vendors: list[tuple[str, str]]) -> dict:
    """Write one self-contained dataset and return its manifest entry."""
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = _rows(cases, vendors)
    checksums: dict[str, str] = {}
    for name, columns in FILES.items():
        buffer = io.StringIO(newline="")
        writer = csv.DictWriter(buffer, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows[name])
        payload = buffer.getvalue().encode("utf-8")
        (out_dir / name).write_bytes(payload)
        checksums[name] = hashlib.sha256(payload).hexdigest()
    labels = rows["labels.csv"]
    return {
        "invoices": len(rows["invoices.csv"]),
        "anomalous_invoices": sum(1 for label in labels if label["is_anomaly"] == "true"),
        "scenarios": dict(sorted(Counter(label["scenario"] for label in labels).items())),
        "categories": dict(sorted(Counter(label["category"] for label in labels).items())),
        "sha256": checksums,
    }


def generate(
    out_dir: Path, *, seed: int, n_invoices: int, dev_fraction: float = 0.6, single: bool = False
) -> dict:
    generator = Generator(seed)
    cases = generator.generate(n_invoices)
    manifest: dict = {
        "generator_version": GENERATOR_VERSION,
        "seed": seed,
        "invoices": n_invoices,
        "currency": CURRENCY,
        "note": "Synthetic data. No real companies, people or transactions.",
    }
    if single:
        manifest["dataset"] = write_dataset(out_dir, cases, generator.vendors)
    else:
        dev, test = split_cases(cases, dev_fraction)
        manifest["dev_fraction"] = dev_fraction
        manifest["splits"] = {
            "dev": write_dataset(out_dir / "dev", dev, generator.vendors),
            "test": write_dataset(out_dir / "test", test, generator.vendors),
        }
    out_dir.mkdir(parents=True, exist_ok=True)
    text = json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    (out_dir / "manifest.json").write_bytes(text.encode("utf-8"))
    return manifest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--invoices", type=int, default=1000)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--dev-fraction", type=float, default=0.6)
    parser.add_argument(
        "--single", action="store_true", help="write one dataset instead of dev/ and test/"
    )
    args = parser.parse_args(argv)
    manifest = generate(
        args.out, seed=args.seed, n_invoices=args.invoices,
        dev_fraction=args.dev_fraction, single=args.single,
    )
    parts = {"dataset": manifest["dataset"]} if args.single else manifest["splits"]
    for name, part in parts.items():
        print(f"{name}: {part['invoices']} invoices, {part['anomalous_invoices']} with an anomaly")
    print(f"Wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
