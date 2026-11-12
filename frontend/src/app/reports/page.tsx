"use client";

import { NeedsAnalysis } from "@/components/shell";
import {
  Card,
  CardHeader,
  ErrorBox,
  LinkButton,
  Loading,
  Notice,
  PageTitle,
  td,
  th,
  useApi,
} from "@/components/ui";
import { API_URL } from "@/lib/api";
import type { Analysis, ImportIssue, ImportRun } from "@/lib/api";
import { PIPELINE_LABELS, STATUS_LABELS, TYPE_LABELS, count, dateTime, duration, label } from "@/lib/format";

type Audit = {
  analysis: Analysis;
  import: ImportRun & { issues: ImportIssue[] };
  reviews: {
    created_at: string;
    reviewer: string;
    finding_pk: number;
    finding_id: string;
    invoice_id: string;
    type: string;
    previous_status: string;
    decision: string;
    note: string;
  }[];
};

function Body({ analysis }: { analysis: Analysis }) {
  const { data, error, loading, reload } = useApi<Audit>(`/api/analyses/${analysis.id}/audit`);
  const base = `${API_URL}/api/analyses/${analysis.id}/export`;
  if (loading) return <Loading what="Loading report" />;
  if (error || !data) return <ErrorBox error={error ?? "No data"} retry={reload} />;
  const run = data.analysis;

  return (
    <div className="flex flex-col gap-6">
      <PageTitle title="Reports" subtitle="Export the findings with their evidence, and the record of who decided what." />
      <Notice>
        Exports describe flags on synthetic or imported data. Amounts are flagged exposure, not confirmed loss or
        savings.
      </Notice>

      <Card>
        <CardHeader title="Exports" />
        <div className="flex flex-wrap gap-3 px-5 py-4">
          <LinkButton href={`${base}/findings.csv`} download>
            Findings and evidence (CSV)
          </LinkButton>
          <LinkButton href={`${base}/findings.json`} download>
            Findings and evidence (JSON)
          </LinkButton>
          <LinkButton href={`${base}/audit.csv`} download>
            Review history (CSV)
          </LinkButton>
        </div>
      </Card>

      <Card>
        <CardHeader title="How this analysis was produced" hint="Enough to run it again and get the same flags." />
        <dl className="grid gap-x-8 gap-y-3 px-5 py-4 text-sm sm:grid-cols-2 lg:grid-cols-3">
          {[
            ["Source", data.import.source],
            ["Import checksum", data.import.checksum.slice(0, 16)],
            ["Imported", dateTime(data.import.imported_at)],
            ["Invoices", count(data.import.record_counts.invoices)],
            ["Rows not imported", count(data.import.issues.length)],
            ["Pipeline", label(PIPELINE_LABELS, run.pipeline)],
            ["Model", run.model ?? "none"],
            ["Model calls", run.model_calls === null ? "none" : count(run.model_calls)],
            ["Tokens in / out", run.input_tokens === null ? "none" : `${count(run.input_tokens)} / ${count(run.output_tokens)}`],
            ["Started", dateTime(run.started_at)],
            ["Run time", duration(run.seconds)],
            ["Model cost", `USD ${run.cost_usd.toFixed(2)}${run.model ? " (local model)" : ""}`],
          ].map(([name, value]) => (
            <div key={name}>
              <dt className="text-xs text-ink-faint">{name}</dt>
              <dd className="break-words font-medium">{value}</dd>
            </div>
          ))}
        </dl>
        <div className="border-t border-line-soft px-5 py-4">
          <p className="text-xs font-medium uppercase tracking-wide text-ink-faint">Detection thresholds used</p>
          <dl className="mt-2 grid gap-x-8 gap-y-1 text-sm sm:grid-cols-2 lg:grid-cols-3">
            {Object.entries(run.config).map(([name, value]) => (
              <div key={name} className="flex justify-between gap-3">
                <dt className="text-ink-soft">{name.replace(/_/g, " ")}</dt>
                <dd className="tabular font-medium">{String(value)}</dd>
              </div>
            ))}
          </dl>
        </div>
      </Card>

      <Card>
        <CardHeader title="Review history" hint="Decisions are only ever added, never edited or removed." />
        {data.reviews.length === 0 ? (
          <p className="px-5 py-6 text-sm text-ink-soft">No reviewer decisions have been recorded for this analysis.</p>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full">
              <thead>
                <tr className="border-b border-line-soft">
                  <th className={th}>When</th>
                  <th className={th}>Reviewer</th>
                  <th className={th}>Finding</th>
                  <th className={th}>Change</th>
                  <th className={th}>Note</th>
                </tr>
              </thead>
              <tbody>
                {data.reviews.map((review, index) => (
                  <tr key={index} className="border-b border-line-soft last:border-0">
                    <td className={`${td} whitespace-nowrap`}>{dateTime(review.created_at)}</td>
                    <td className={td}>{review.reviewer}</td>
                    <td className={td}>
                      <a href={`/findings?id=${review.finding_pk}`} className="font-medium text-teal hover:underline">
                        {label(TYPE_LABELS, review.type)}
                      </a>
                      <div className="font-mono text-xs text-ink-faint">{review.invoice_id}</div>
                    </td>
                    <td className={td}>
                      {label(STATUS_LABELS, review.previous_status)} → {label(STATUS_LABELS, review.decision)}
                    </td>
                    <td className={`${td} text-ink-soft`}>{review.note}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}

export default function ReportsPage() {
  return <NeedsAnalysis>{(analysis) => <Body key={analysis.id} analysis={analysis} />}</NeedsAnalysis>;
}
