"""Run a pipeline on a labelled dataset, score it, and keep everything.

Every run writes its own directory holding the raw predictions, the scorer's
decision for each invoice, the metrics and the metadata needed to repeat it.
Only the rules pipeline exists so far; the LLM pipelines will plug in here.
"""

from __future__ import annotations

import csv
import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from app.experiments.labels import is_held_out, load_labels
from app.experiments.scorer import SCORER_VERSION, ScoreResult, score
from app.schemas.findings import DetectionConfig, Finding
from app.services.importer import import_directory
from app.services.reconcile import reconcile

PIPELINES = ("rules",)


class HeldOutError(RuntimeError):
    """Refusing to score the held-out split without an explicit decision."""


@dataclass
class ExperimentRun:
    run_id: str
    metadata: dict
    predictions: list[Finding]
    result: ScoreResult


def guard_held_out(dataset_dir: str | Path, final: bool) -> bool:
    """Stop an accidental look at the test split. Returns whether it is one."""
    held_out = is_held_out(dataset_dir)
    if held_out and not final:
        raise HeldOutError(
            f"{dataset_dir} is the held-out test split. Scoring it is meant to happen once,"
            " after every pipeline's configuration is frozen. Pass --final to confirm."
        )
    return held_out


def load_predictions(path: str | Path) -> list[Finding]:
    """Read predictions saved as JSON Lines, one finding per line."""
    findings: list[Finding] = []
    with Path(path).open(encoding="utf-8") as handle:
        for number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                findings.append(Finding.model_validate_json(line))
            except ValueError as exc:
                raise ValueError(f"{path}:{number}: not a valid finding: {exc}") from exc
    return findings


def _generator_info(dataset_dir: Path) -> dict | None:
    for candidate in (dataset_dir / "manifest.json", dataset_dir.parent / "manifest.json"):
        if candidate.is_file():
            manifest = json.loads(candidate.read_text(encoding="utf-8"))
            return {key: manifest.get(key) for key in ("generator_version", "seed", "invoices")}
    return None


def run_experiment(
    dataset_dir: str | Path,
    *,
    pipeline: str = "rules",
    config: DetectionConfig | None = None,
    final: bool = False,
    bootstrap_resamples: int = 1000,
    bootstrap_seed: int = 0,
) -> ExperimentRun:
    if pipeline not in PIPELINES:
        raise ValueError(f"unknown pipeline {pipeline!r}; available: {', '.join(PIPELINES)}")
    directory = Path(dataset_dir)
    held_out = guard_held_out(directory, final)
    labels = load_labels(directory)
    config = config or DetectionConfig()

    started_at = datetime.now(UTC)
    started = time.perf_counter()
    imported = import_directory(directory)
    reconciled = reconcile(imported, config)
    seconds = time.perf_counter() - started

    result = score(
        labels, reconciled.findings, imported.dataset,
        bootstrap_resamples=bootstrap_resamples, bootstrap_seed=bootstrap_seed,
    )
    invoices = len(imported.dataset.invoices)
    cost_usd = 0.0
    metadata = {
        "pipeline": pipeline,
        "dataset": {
            "path": str(directory),
            "checksum": imported.run.checksum,
            "held_out_split": held_out,
            "generator": _generator_info(directory),
            "record_counts": imported.run.record_counts,
            "import_issues": len(imported.issues),
        },
        "config": config.model_dump(mode="json"),
        "model": None,
        "started_at": started_at.isoformat(),
        "seconds": round(seconds, 4),
        "ms_per_invoice": round(seconds * 1000 / invoices, 4) if invoices else None,
        "cost_usd": cost_usd,
        "cost_usd_per_1000_invoices": cost_usd / invoices * 1000 if invoices else None,
        "cost_note": "No LLM or API calls. The cost of local compute is not counted.",
        "scorer_version": SCORER_VERSION,
    }
    run_id = f"{pipeline}-{imported.run.checksum[:8]}-{started_at.strftime('%Y%m%dT%H%M%SZ')}"
    return ExperimentRun(
        run_id=run_id, metadata=metadata, predictions=reconciled.findings, result=result
    )


def summary_row(run: ExperimentRun) -> dict:
    """One flat row per run, for comparing runs side by side."""
    report, meta = run.result.report, run.metadata
    return {
        "run_id": run.run_id,
        "pipeline": meta["pipeline"],
        "held_out_split": meta["dataset"]["held_out_split"],
        "invoices": report.invoices,
        "anomalous_invoices": report.anomalous_invoices,
        "true_positives": report.true_positives,
        "false_positives": report.false_positives,
        "false_negatives": report.false_negatives,
        "precision": report.precision.value,
        "recall": report.recall.value,
        "f1": report.f1.value,
        "false_positive_rate": report.false_positive_rate.value,
        "manual_review_invoices": report.manual_review_invoices,
        "amount_accuracy": report.amount_accuracy,
        "grounding_rate": report.grounding_rate,
        "evidence_coverage": report.evidence_coverage,
        "seconds": meta["seconds"],
        "cost_usd": meta["cost_usd"],
        "cost_usd_per_1000_invoices": meta["cost_usd_per_1000_invoices"],
    }


def save_run(run: ExperimentRun, out_dir: str | Path) -> Path:
    target = Path(out_dir) / run.run_id
    target.mkdir(parents=True, exist_ok=True)

    def write(name: str, text: str) -> None:
        (target / name).write_text(text, encoding="utf-8", newline="\n")

    write("run.json", json.dumps(run.metadata, indent=2, sort_keys=True) + "\n")
    write("predictions.jsonl", "".join(f.model_dump_json() + "\n" for f in run.predictions))
    write("metrics.json", run.result.report.model_dump_json(indent=2) + "\n")

    with (target / "per_invoice.csv").open("w", encoding="utf-8", newline="") as handle:
        columns = list(type(run.result.outcomes[0]).model_fields)
        writer = csv.DictWriter(handle, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        for outcome in run.result.outcomes:
            row = outcome.model_dump()
            row["predicted"] = ";".join(row["predicted"])
            row["extra_types"] = ";".join(row["extra_types"])
            writer.writerow(row)

    with (target / "summary.csv").open("w", encoding="utf-8", newline="") as handle:
        row = summary_row(run)
        writer = csv.DictWriter(handle, fieldnames=list(row), lineterminator="\n")
        writer.writeheader()
        writer.writerow(row)
    return target
