"""Experiment Lab: index saved experiment runs and launch new ones.

Runs are files first. The published runs live in ``results/experiments`` and
are never written to from the app. Runs launched from the app are saved under
the local data directory. The database only indexes both so they can be
listed and compared.
"""

from __future__ import annotations

import csv
import json
import os
import threading
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import delete
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import models as m
from app.database.session import REPO_ROOT, data_dir, session_factory
from app.experiments.labels import LABELS_FILE, is_held_out
from app.experiments.runner import run_experiment, save_run
from app.llm.base import LLMClient, LLMConfig
from app.schemas.findings import DetectionConfig


def published_dir() -> Path:
    return Path(os.environ.get("RECONLENS_RESULTS_DIR", REPO_ROOT / "results" / "experiments"))


def local_dir() -> Path:
    directory = data_dir() / "experiments"
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def demo_dir() -> Path:
    default = REPO_ROOT / "datasets" / "samples" / "demo"
    return Path(os.environ.get("RECONLENS_DEMO_DIR", default))


def datasets() -> list[dict]:
    """Labelled datasets a run may be launched on. The held-out split is never offered."""
    candidates = [("demo", "Demo dataset (120 invoices)", demo_dir())]
    generated = Path(os.environ.get("RECONLENS_GENERATED_DIR", REPO_ROOT / "datasets" / "generated"))
    if generated.is_dir():
        for version in sorted(p for p in generated.iterdir() if p.is_dir()):
            candidates.append(
                (f"{version.name}-dev", f"Generated {version.name}, development split", version / "dev")
            )
    found = []
    for key, name, path in candidates:
        if (path / LABELS_FILE).is_file() and not is_held_out(path):
            with (path / LABELS_FILE).open(encoding="utf-8") as handle:
                invoices = sum(1 for _ in handle) - 1
            found.append({"key": key, "name": name, "path": str(path), "invoices": invoices})
    return found


def _as_list(raw: str) -> list[str]:
    return [part for part in raw.split(";") if part]


def _as_int(raw: str) -> int | None:
    return int(raw) if raw not in ("", "None") else None


def _as_bool(raw: str) -> bool | None:
    return {"True": True, "False": False}.get(raw)


_index_lock = threading.Lock()


def index_run(session: Session, folder: Path, origin: str) -> bool:
    """Index one saved run folder. Returns whether it was added.

    A request listing the runs and the worker that just saved one can both see
    a new folder, so indexing is done one at a time and a run already indexed
    by the other is left alone.
    """
    with _index_lock:
        try:
            return _index_run(session, folder, origin)
        except IntegrityError:
            session.rollback()
            return False


def _index_run(session: Session, folder: Path, origin: str) -> bool:
    run_file, metrics_file = folder / "run.json", folder / "metrics.json"
    outcomes_file = folder / "per_invoice.csv"
    if not (run_file.is_file() and metrics_file.is_file() and outcomes_file.is_file()):
        return False
    if session.get(m.ExperimentRunRow, folder.name) is not None:
        return False
    meta = json.loads(run_file.read_text(encoding="utf-8"))
    metrics = json.loads(metrics_file.read_text(encoding="utf-8"))
    llm = meta.get("llm") or {}
    session.add(
        m.ExperimentRunRow(
            run_id=folder.name,
            pipeline=meta["pipeline"],
            model=llm.get("model"),
            llm_seed=(llm.get("settings") or {}).get("seed"),
            status="completed",
            origin=origin,
            held_out_split=bool(meta["dataset"].get("held_out_split")),
            dataset_path=meta["dataset"]["path"],
            dataset_checksum=meta["dataset"]["checksum"],
            generator=meta["dataset"].get("generator"),
            started_at=datetime.fromisoformat(meta["started_at"]),
            seconds=meta.get("seconds"),
            cost_usd=meta.get("cost_usd") or 0.0,
            run_metadata=meta,
            metrics=metrics,
        )
    )
    session.flush()  # the run row must exist before its predictions refer to it
    by_invoice: dict[str, list[dict]] = defaultdict(list)
    predictions = folder / "predictions.jsonl"
    if predictions.is_file():
        with predictions.open(encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    finding = json.loads(line)
                    by_invoice[finding["invoice_id"]].append(finding)
    with outcomes_file.open(encoding="utf-8", newline="") as handle:
        session.add_all(
            m.ExperimentPredictionRow(
                run_id=folder.name,
                invoice_id=row["invoice_id"],
                scenario=row["scenario"],
                expected=row["expected"],
                predicted=_as_list(row["predicted"]),
                outcome=row["outcome"],
                extra_types=_as_list(row["extra_types"]),
                amount_expected_minor=_as_int(row["amount_expected_minor"]),
                amount_predicted_minor=_as_int(row["amount_predicted_minor"]),
                amount_exact=_as_bool(row["amount_exact"]),
                findings=by_invoice.get(row["invoice_id"], []),
            )
            for row in csv.DictReader(handle)
        )
    session.commit()
    return True


def sync(session: Session) -> int:
    """Index any saved run folders the database has not seen yet."""
    added = 0
    for directory, origin in ((published_dir(), "published"), (local_dir(), "local")):
        if not directory.is_dir():
            continue
        for folder in sorted(p for p in directory.iterdir() if p.is_dir()):
            if not folder.name.startswith("_"):
                added += index_run(session, folder, origin)
    return added


def launch(
    session: Session,
    *,
    pipeline: str,
    dataset_key: str,
    sample: int | None,
    llm_seed: int,
    config: DetectionConfig,
    llm_config: LLMConfig,
    client: LLMClient | None = None,
    background: bool = True,
) -> m.ExperimentRunRow:
    """Run one pipeline on a labelled dataset and index the result."""
    chosen = next((d for d in datasets() if d["key"] == dataset_key), None)
    if chosen is None:
        raise ValueError(f"unknown dataset {dataset_key!r}")
    started = datetime.now(UTC)
    placeholder = f"pending-{pipeline}-{started.strftime('%Y%m%dT%H%M%S%fZ')}"
    llm_config = llm_config.model_copy(update={"seed": llm_seed})
    row = m.ExperimentRunRow(
        run_id=placeholder,
        pipeline=pipeline,
        model=llm_config.model if pipeline != "rules" else None,
        llm_seed=llm_seed if pipeline != "rules" else None,
        status="running",
        origin="local",
        dataset_path=chosen["path"],
        dataset_checksum="",
        started_at=started,
        run_metadata={"dataset": {"path": chosen["path"], "name": chosen["name"]}},
    )
    session.add(row)
    session.commit()

    def work(own: Session) -> None:
        pending = own.get(m.ExperimentRunRow, placeholder)

        def progress(done: int, total: int) -> None:
            pending.progress_done, pending.progress_total = done, total
            own.commit()

        try:
            run = run_experiment(
                chosen["path"],
                pipeline=pipeline,
                config=config,
                llm_config=llm_config,
                client=client,
                sample=sample,
                cache_dir=data_dir() / "cache",
                progress=progress,
            )
            llm = run.metadata["llm"] or {}
            reviewed = llm.get("invoices_reviewed") or 0
            if pipeline != "rules" and reviewed and llm.get("invoices_failed") == reviewed:
                raise RuntimeError("every model call failed, so the run was not scored")
            folder = save_run(run, local_dir())
            own.execute(delete(m.ExperimentRunRow).where(m.ExperimentRunRow.run_id == placeholder))
            own.commit()
            index_run(own, folder, "local")
        except Exception as exc:  # noqa: BLE001 - recorded, then shown to the user
            own.rollback()
            pending.status = "failed"
            pending.error = f"{type(exc).__name__}: {exc}"
            own.commit()

    if background:

        def threaded() -> None:
            with session_factory()() as own:
                work(own)

        threading.Thread(target=threaded, name=placeholder, daemon=True).start()
    else:
        work(session)
    return row

