"""Run a pipeline on a labelled dataset, score it, and keep everything.

Every run writes its own directory holding the raw predictions, the model's
raw replies and the validator's decisions (for the LLM pipelines), the
scorer's decision for each invoice, the metrics, and the metadata needed to
repeat it.
"""

from __future__ import annotations

import csv
import json
import random
import re
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from app.detectors.hybrid import run_hybrid
from app.detectors.llm import (
    PROMPT_VERSION,
    InvoiceReview,
    LLMDetector,
    prompt_fingerprint,
)
from app.experiments.labels import is_held_out, load_labels
from app.experiments.scorer import SCORER_VERSION, ScoreResult, score
from app.llm.base import LLMClient, LLMConfig, make_client
from app.schemas.findings import DetectionConfig, Finding
from app.services.importer import import_directory
from app.services.reconcile import reconcile

PIPELINES = ("rules", "llm", "hybrid")


class HeldOutError(RuntimeError):
    """Refusing to score the held-out split without an explicit decision."""


@dataclass
class ExperimentRun:
    run_id: str
    metadata: dict
    predictions: list[Finding]
    result: ScoreResult
    reviews: list[InvoiceReview] = field(default_factory=list)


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
    llm_config: LLMConfig | None = None,
    client: LLMClient | None = None,
    final: bool = False,
    sample: int | None = None,
    sample_seed: int = 0,
    cache_dir: str | Path | None = None,
    bootstrap_resamples: int = 1000,
    bootstrap_seed: int = 0,
    progress: Callable[[int, int], None] | None = None,
) -> ExperimentRun:
    """Run one pipeline once and score it.

    ``sample`` scores a seeded random subset of invoices, for quick checks on
    development data. The model still sees the full dataset's records when it
    reviews a sampled invoice.
    """
    if pipeline not in PIPELINES:
        raise ValueError(f"unknown pipeline {pipeline!r}; available: {', '.join(PIPELINES)}")
    directory = Path(dataset_dir)
    held_out = guard_held_out(directory, final)
    labels = load_labels(directory)
    config = config or DetectionConfig()
    uses_model = pipeline != "rules"

    if sample is not None and sample < len(labels):
        chosen = set(random.Random(sample_seed).sample(sorted(labels), sample))
        labels = {invoice_id: labels[invoice_id] for invoice_id in sorted(chosen)}
    scored_ids = set(labels)

    started_at = datetime.now(UTC)
    started = time.perf_counter()
    imported = import_directory(directory)
    data = imported.dataset

    reviews: list[InvoiceReview] = []
    llm_block: dict | None = None
    if not uses_model:
        predictions = reconcile(imported, config).findings
    else:
        llm_config = llm_config or LLMConfig()
        client = client or make_client(llm_config)
        cache_path = None
        if cache_dir is not None:
            model_slug = re.sub(r"[^A-Za-z0-9]+", "-", client.model).strip("-")
            cache_path = Path(cache_dir) / (
                f"{pipeline}-{model_slug}-{imported.run.checksum[:8]}"
                f"-seed{llm_config.seed}-prompt{prompt_fingerprint()}.jsonl"
            )
        detector = LLMDetector(
            data, client, llm_config, config,
            pipeline=pipeline, cache_path=cache_path, progress=progress,
        )
        llm_block = {
            "provider": llm_config.provider,
            "model": client.model,
            "settings": llm_config.model_dump(mode="json"),
            "prompt_version": PROMPT_VERSION,
            "prompt_fingerprint": prompt_fingerprint(),
        }
        if pipeline == "llm":
            run = detector.review(sorted(scored_ids))
            predictions, reviews = run.findings, run.reviews
            llm_block.update(run.totals())
        else:
            hybrid = run_hybrid(data, detector, config, only=scored_ids)
            predictions, reviews = hybrid.findings, hybrid.llm.reviews
            llm_block.update(hybrid.llm.totals())
            llm_block["escalated_invoices"] = len(hybrid.escalations)
            llm_block["escalations_by_trigger"] = dict(
                sorted(Counter(t for ts in hybrid.escalations.values() for t in ts).items())
            )
            llm_block["po_links_named_and_verified"] = hybrid.po_links_verified
            llm_block["po_links_not_verified"] = hybrid.po_links_not_verified
            llm_block["rule_findings_replaced_by_model"] = hybrid.rule_findings_replaced
            llm_block["model_findings_outside_policy_ignored"] = hybrid.model_findings_ignored
            llm_block["model_findings_failed_arithmetic"] = (
                hybrid.model_findings_failed_arithmetic
            )
        llm_block["failed_invoice_ids"] = [r.invoice_id for r in reviews if r.status == "failed"]

    predictions = [f for f in predictions if f.invoice_id in scored_ids]
    seconds = time.perf_counter() - started

    result = score(
        labels, predictions, data,
        bootstrap_resamples=bootstrap_resamples, bootstrap_seed=bootstrap_seed,
    )
    invoices = len(scored_ids)
    cost_usd = 0.0
    if uses_model:
        cost_note = (
            "Local inference: no API fees. Hardware and electricity are not costed. Token"
            " counts are recorded so the cost on a paid API can be estimated."
        )
    else:
        cost_note = "No LLM or API calls. The cost of local compute is not counted."
    metadata = {
        "pipeline": pipeline,
        "dataset": {
            "path": str(directory),
            "checksum": imported.run.checksum,
            "held_out_split": held_out,
            "generator": _generator_info(directory),
            "record_counts": imported.run.record_counts,
            "import_issues": len(imported.issues),
            "invoices_scored": invoices,
            "sample": {"size": sample, "seed": sample_seed} if sample is not None else None,
        },
        "config": config.model_dump(mode="json"),
        "llm": llm_block,
        "started_at": started_at.isoformat(),
        "seconds": round(seconds, 4),
        "ms_per_invoice": round(seconds * 1000 / invoices, 4) if invoices else None,
        "cost_usd": cost_usd,
        "cost_usd_per_1000_invoices": cost_usd / invoices * 1000 if invoices else None,
        "cost_note": cost_note,
        "scorer_version": SCORER_VERSION,
    }
    run_id = f"{pipeline}-{imported.run.checksum[:8]}-{started_at.strftime('%Y%m%dT%H%M%SZ')}"
    return ExperimentRun(
        run_id=run_id, metadata=metadata, predictions=predictions, result=result, reviews=reviews
    )


def summary_row(run: ExperimentRun) -> dict:
    """One flat row per run, for comparing runs side by side."""
    report, meta = run.result.report, run.metadata
    llm = meta["llm"] or {}
    return {
        "run_id": run.run_id,
        "pipeline": meta["pipeline"],
        "model": llm.get("model"),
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
        "model_calls": llm.get("model_calls"),
        "invoices_failed": llm.get("invoices_failed"),
        "input_tokens": llm.get("input_tokens"),
        "output_tokens": llm.get("output_tokens"),
        "citation_validity_rate": llm.get("citation_validity_rate"),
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
    if run.reviews:
        # The model's raw replies and what the validator did with them.
        write("model_reviews.jsonl", "".join(r.model_dump_json() + "\n" for r in run.reviews))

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
