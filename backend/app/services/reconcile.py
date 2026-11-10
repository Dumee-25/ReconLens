"""Run the rules pipeline end to end and save the results."""

from __future__ import annotations

import json
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from app.detectors import rules
from app.schemas.findings import DetectionConfig, Finding, ImportIssue, ImportRun, RecordLink
from app.services.importer import ImportResult, import_directory
from app.services.matching import match_records


@dataclass
class ReconciliationResult:
    run: ImportRun
    issues: list[ImportIssue]
    links: list[RecordLink]
    findings: list[Finding]
    config: DetectionConfig
    seconds: float

    def summary(self) -> dict:
        exposure: Counter[str] = Counter()
        for finding in self.findings:
            if finding.amount_minor is not None and finding.currency:
                # Kept per currency: amounts in different currencies are never added.
                exposure[finding.currency] += finding.amount_minor
        unlinked = self.run.record_counts["invoices"] - sum(
            1 for link in self.links if link.source_type == "invoice"
        )
        return {
            "run_id": self.run.run_id,
            "source": self.run.source,
            "import_status": self.run.status,
            "record_counts": self.run.record_counts,
            "import_issues": len(self.issues),
            "invoices_without_po_link": unlinked,
            "links_by_method": dict(
                sorted(Counter(f"{link.source_type}:{link.method}" for link in self.links).items())
            ),
            "findings": len(self.findings),
            "findings_by_type": dict(sorted(Counter(f.type.value for f in self.findings).items())),
            "findings_by_severity": dict(
                sorted(Counter(f.severity.value for f in self.findings).items())
            ),
            "flagged_invoices": len({f.invoice_id for f in self.findings}),
            "flagged_exposure_minor": dict(sorted(exposure.items())),
            "pipeline": "rules",
            "seconds": round(self.seconds, 3),
        }


def reconcile(imported: ImportResult, config: DetectionConfig | None = None) -> ReconciliationResult:
    config = config or DetectionConfig()
    started = time.perf_counter()
    matches = match_records(imported.dataset, config)
    findings = rules.detect(imported.dataset, matches, config)
    return ReconciliationResult(
        run=imported.run,
        issues=imported.issues,
        links=matches.links,
        findings=findings,
        config=config,
        seconds=time.perf_counter() - started,
    )


def reconcile_directory(
    path: str | Path, config: DetectionConfig | None = None
) -> ReconciliationResult:
    return reconcile(import_directory(path), config)


def save(result: ReconciliationResult, out_dir: str | Path) -> Path:
    """Write the run manifest, findings, links and import issues as JSON."""
    target = Path(out_dir) / result.run.run_id
    target.mkdir(parents=True, exist_ok=True)

    def dump(name: str, payload: object) -> None:
        text = json.dumps(payload, indent=2, sort_keys=True)
        (target / name).write_text(text + "\n", encoding="utf-8", newline="\n")

    dump(
        "manifest.json",
        {
            "import_run": result.run.model_dump(mode="json"),
            "config": result.config.model_dump(mode="json"),
            "summary": result.summary(),
        },
    )
    dump("findings.json", [f.model_dump(mode="json") for f in result.findings])
    dump("links.json", [link.model_dump(mode="json") for link in result.links])
    dump("import_issues.json", [issue.model_dump(mode="json") for issue in result.issues])
    return target
