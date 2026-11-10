"""Command line entry point.

    python -m app.cli reconcile ../datasets/samples/demo
    python -m app.cli evaluate ../datasets/generated/v1/dev --out ../results/experiments
    python -m app.cli score ../datasets/generated/v1/dev predictions.jsonl
"""

from __future__ import annotations

import argparse
import json
import sys

from app.experiments.labels import LabelError, load_labels
from app.experiments.runner import (
    PIPELINES,
    HeldOutError,
    guard_held_out,
    load_predictions,
    run_experiment,
    save_run,
)
from app.experiments.scorer import ScoreReport, score
from app.llm.base import LLMConfig, LLMError
from app.services.importer import import_directory
from app.services.money import format_money
from app.services.reconcile import reconcile_directory, save


def _percent(value: float | None) -> str:
    return "n/a" if value is None else f"{value:.1%}"


def _print_report(report: ScoreReport) -> None:
    def with_interval(metric) -> str:
        if metric.ci95_low is None:
            return _percent(metric.value)
        return f"{_percent(metric.value)}  (95% CI {metric.ci95_low:.1%} to {metric.ci95_high:.1%})"

    print(
        f"{report.invoices} invoices: {report.anomalous_invoices} with a planted anomaly,"
        f" {report.valid_invoices} without"
    )
    print(
        f"  true positives {report.true_positives}, false positives {report.false_positives},"
        f" false negatives {report.false_negatives}"
    )
    print(f"  precision            {with_interval(report.precision)}")
    print(f"  recall               {with_interval(report.recall)}")
    print(f"  F1                   {with_interval(report.f1)}")
    print(f"  false-positive rate  {with_interval(report.false_positive_rate)}")
    print(
        f"  manual review        {report.manual_review_invoices} invoice(s)"
        f" ({_percent(report.manual_review_share)})"
    )
    for currency, exposure in report.exposure.items():
        print(
            f"  exposure identified  {_percent(exposure.rate)} of"
            f" {format_money(exposure.labelled_minor, currency)} labelled"
        )
    print(
        f"  amount accuracy      {_percent(report.amount_accuracy)}"
        f" ({report.amounts_exact} of {report.amounts_scored} exact)"
    )
    if report.grounding_checked:
        print(
            f"  grounding            {_percent(report.grounding_rate)}"
            f" ({report.grounded_findings} of {report.predictions} findings)"
        )
    print(f"  evidence coverage    {_percent(report.evidence_coverage)}")
    if report.repeated_flags_collapsed:
        print(f"  {report.repeated_flags_collapsed} repeated flag(s) counted once")
    if report.predictions_on_unknown_invoices:
        print(f"  {report.predictions_on_unknown_invoices} prediction(s) on unknown invoices")


def _evaluate(args: argparse.Namespace) -> int:
    llm_config = LLMConfig(
        model=args.model, base_url=args.ollama_url, seed=args.llm_seed, max_calls=args.max_calls
    )
    cache_dir = args.cache_dir or (f"{args.out}/_cache" if args.out else None)

    def progress(done: int, total: int) -> None:
        if done == total or done % 10 == 0:
            print(f"  reviewed {done} of {total} invoices", file=sys.stderr, flush=True)

    try:
        run = run_experiment(
            args.dataset, pipeline=args.pipeline, llm_config=llm_config, final=args.final,
            sample=args.sample, sample_seed=args.sample_seed, cache_dir=cache_dir,
            bootstrap_resamples=args.bootstrap, bootstrap_seed=args.seed, progress=progress,
        )
    except (HeldOutError, LabelError, LLMError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    llm = run.metadata["llm"]
    if args.json:
        print(run.result.report.model_dump_json(indent=2))
    else:
        split = "HELD-OUT TEST SPLIT" if run.metadata["dataset"]["held_out_split"] else "dataset"
        print(f"Pipeline '{run.metadata['pipeline']}' on {split} {args.dataset}")
        print("Synthetic data. These are benchmark figures, not real-world savings.")
        if run.metadata["dataset"]["sample"]:
            print(f"A sample of {run.metadata['dataset']['invoices_scored']} invoices, not the full set.")
        _print_report(run.result.report)
        print(
            f"  time                 {run.metadata['seconds']}s"
            f" ({run.metadata['ms_per_invoice']} ms per invoice)"
        )
        print(f"  LLM/API cost         USD {run.metadata['cost_usd']:.2f}")
        if llm:
            print(f"  model                {llm['model']} ({llm['provider']})")
            if "escalated_invoices" in llm:
                print(f"  escalated to model   {llm['escalated_invoices']} invoice(s)")
            print(
                f"  model calls          {llm['model_calls']}"
                f" ({llm['input_tokens']} tokens in, {llm['output_tokens']} out)"
            )
            print(
                f"  model findings       {llm['findings_accepted']} accepted,"
                f" {llm['findings_rejected']} rejected for lack of valid evidence"
            )
            print(f"  citations valid      {_percent(llm['citation_validity_rate'])}")
    if llm and (llm["invoices_failed"] or llm["invoices_skipped_for_budget"]):
        # Never let a partial run pass for a complete one.
        print(
            f"WARNING: {llm['invoices_failed']} invoice(s) failed and"
            f" {llm['invoices_skipped_for_budget']} were skipped for budget. They count as"
            " not flagged, so these figures understate the pipeline.",
            file=sys.stderr,
        )
    if args.out:
        print(f"\nSaved run to {save_run(run, args.out)}", file=sys.stderr)
    return 0


def _score(args: argparse.Namespace) -> int:
    try:
        guard_held_out(args.dataset, args.final)
        labels = load_labels(args.dataset)
        predictions = load_predictions(args.predictions)
    except (HeldOutError, LabelError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    dataset = import_directory(args.dataset).dataset
    report = score(
        labels, predictions, dataset,
        bootstrap_resamples=args.bootstrap, bootstrap_seed=args.seed,
    ).report
    if args.json:
        print(report.model_dump_json(indent=2))
    else:
        _print_report(report)
    return 0


def _reconcile(args: argparse.Namespace) -> int:
    result = reconcile_directory(args.dataset)
    summary = result.summary()
    if args.json:
        print(json.dumps(summary, indent=2))
    else:
        counts = summary["record_counts"]
        print(f"Import {summary['run_id']}: {summary['import_status']}")
        print(
            f"  {counts['invoices']} invoices, {counts['purchase_orders']} purchase orders,"
            f" {counts['goods_receipts']} receipts, {counts['payments']} payments"
        )
        print(f"  {summary['import_issues']} import issue(s)")
        for issue in result.issues[: args.show]:
            where = f"{issue.file}:{issue.row}" if issue.row else issue.file
            print(f"    {where}: {issue.message}")
        print(
            f"Findings: {summary['findings']} flag(s) on {summary['flagged_invoices']} invoice(s)"
            f" in {summary['seconds']}s"
        )
        for kind, count in summary["findings_by_type"].items():
            print(f"  {kind:<24}{count:>5}")
        for currency, minor in summary["flagged_exposure_minor"].items():
            print(f"Flagged exposure (not confirmed loss): {format_money(minor, currency)}")
        for finding in result.findings[: args.show]:
            print(f"\n[{finding.severity.value}] {finding.type.value} {finding.finding_id}")
            print(f"  {finding.explanation}")
    if args.out:
        print(f"\nSaved run to {save(result, args.out)}", file=sys.stderr)
    return 1 if result.run.status == "failed" else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="reconlens")
    commands = parser.add_subparsers(dest="command", required=True)
    rec = commands.add_parser("reconcile", help="import a dataset directory and run the rules")
    rec.add_argument("dataset", help="directory containing the CSV files")
    rec.add_argument("--out", help="directory to save the run under (e.g. ../results/runs)")
    rec.add_argument("--json", action="store_true", help="print the summary as JSON")
    rec.add_argument("--show", type=int, default=5, help="how many findings to print")
    rec.set_defaults(func=_reconcile)

    def scoring_options(command: argparse.ArgumentParser) -> None:
        command.add_argument(
            "--final", action="store_true",
            help="confirm scoring the held-out test split (do this once, after freezing configs)",
        )
        command.add_argument("--bootstrap", type=int, default=1000, help="bootstrap resamples")
        command.add_argument("--seed", type=int, default=0, help="bootstrap seed")
        command.add_argument("--json", action="store_true", help="print the full report as JSON")

    ev = commands.add_parser("evaluate", help="run a pipeline on a labelled dataset and score it")
    ev.add_argument("dataset", help="dataset directory containing labels.csv")
    ev.add_argument("--pipeline", default="rules", choices=PIPELINES, help="pipeline to run")
    ev.add_argument("--out", help="directory to save the run under (e.g. ../results/experiments)")
    ev.add_argument("--model", default=LLMConfig().model, help="Ollama model for llm and hybrid")
    ev.add_argument("--ollama-url", default=LLMConfig().base_url, help="Ollama server address")
    ev.add_argument("--llm-seed", type=int, default=0, help="model sampling seed (vary per run)")
    ev.add_argument("--max-calls", type=int, help="stop calling the model after this many calls")
    ev.add_argument("--sample", type=int, help="score a random sample of this many invoices")
    ev.add_argument("--sample-seed", type=int, default=0, help="seed for --sample")
    ev.add_argument(
        "--cache-dir", help="where model replies are kept so an interrupted run can resume"
    )
    scoring_options(ev)
    ev.set_defaults(func=_evaluate)

    sc = commands.add_parser("score", help="score saved predictions against a labelled dataset")
    sc.add_argument("dataset", help="dataset directory containing labels.csv")
    sc.add_argument("predictions", help="predictions.jsonl, one finding per line")
    scoring_options(sc)
    sc.set_defaults(func=_score)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
