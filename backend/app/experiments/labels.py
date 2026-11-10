"""Ground-truth labels written by the dataset generator."""

from __future__ import annotations

import csv
import json
from pathlib import Path

from pydantic import BaseModel

from app.schemas.findings import FindingType
from app.services.money import parse_currency, parse_money

LABELS_FILE = "labels.csv"


class LabelError(ValueError):
    """The labels file is missing, malformed or inconsistent."""


class Label(BaseModel):
    invoice_id: str
    scenario: str
    is_anomaly: bool
    category: FindingType | None
    amount_minor: int | None
    currency: str
    related_record_ids: list[str]
    # Each entry is "record_type.field", e.g. "invoice_line.unit_price".
    expected_evidence: list[str]


def _split(raw: str) -> list[str]:
    return [part for part in raw.split(";") if part]


def load_labels(dataset_dir: str | Path) -> dict[str, Label]:
    path = Path(dataset_dir) / LABELS_FILE
    if not path.is_file():
        raise LabelError(f"{path} not found: this dataset has no ground truth to score against")
    labels: dict[str, Label] = {}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        for line, row in enumerate(csv.DictReader(handle), start=2):
            try:
                if row["is_anomaly"] not in ("true", "false"):
                    raise ValueError(f"is_anomaly must be true or false, got {row['is_anomaly']!r}")
                is_anomaly = row["is_anomaly"] == "true"
                if is_anomaly == (row["category"] == "none"):
                    raise ValueError("category must be 'none' exactly when is_anomaly is false")
                currency = parse_currency(row["currency"])
                label = Label(
                    invoice_id=row["invoice_id"],
                    scenario=row["scenario"],
                    is_anomaly=is_anomaly,
                    category=FindingType(row["category"]) if is_anomaly else None,
                    amount_minor=(
                        parse_money(row["amount"], currency, field="amount")
                        if row["amount"]
                        else None
                    ),
                    currency=currency,
                    related_record_ids=_split(row["related_record_ids"]),
                    expected_evidence=_split(row["expected_evidence"]),
                )
            except (KeyError, ValueError) as exc:
                raise LabelError(f"{path}:{line}: {exc}") from exc
            if label.invoice_id in labels:
                raise LabelError(f"{path}:{line}: duplicate label for {label.invoice_id}")
            labels[label.invoice_id] = label
    if not labels:
        raise LabelError(f"{path} has no rows")
    return labels


def is_held_out(dataset_dir: str | Path) -> bool:
    """True for the ``test`` split of a generated dataset.

    The generator writes ``dev/`` and ``test/`` next to a ``manifest.json``
    that lists both.
    """
    directory = Path(dataset_dir).resolve()
    manifest = directory.parent / "manifest.json"
    if directory.name != "test" or not manifest.is_file():
        return False
    try:
        return "test" in json.loads(manifest.read_text(encoding="utf-8")).get("splits", {})
    except (OSError, ValueError):
        return False
