"""Command line entry point.

    python -m app.cli reconcile ../datasets/samples/demo
"""

from __future__ import annotations

import argparse
import json
import sys

from app.services.money import format_money
from app.services.reconcile import reconcile_directory, save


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
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
