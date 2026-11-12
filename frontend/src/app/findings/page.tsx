"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useState } from "react";

import { Documents, LinkNote } from "@/components/documents";
import { NeedsAnalysis, useWorkspace } from "@/components/shell";
import {
  Badge,
  Button,
  Card,
  CardHeader,
  Empty,
  ErrorBox,
  Loading,
  Notice,
  PageTitle,
  SeverityBadge,
  StatusBadge,
  errorText,
  inputClass,
  td,
  th,
  useApi,
  useStored,
} from "@/components/ui";
import { post } from "@/lib/api";
import type { Analysis, Finding, FindingDetail, Review } from "@/lib/api";
import {
  METHOD_LABELS,
  PIPELINE_LABELS,
  STATUS_LABELS,
  TYPE_LABELS,
  dateTime,
  fieldLabel,
  label,
} from "@/lib/format";

const REVIEWER_KEY = "reconlens.reviewer";

function List({ analysis }: { analysis: Analysis }) {
  const [type, setType] = useState("");
  const [status, setStatus] = useState("");
  const [severity, setSeverity] = useState("");
  const [query, setQuery] = useState("");
  const params = new URLSearchParams({ type, status, severity, q: query });
  const { data, error, loading, reload } = useApi<{ total: number; items: Finding[] }>(
    `/api/analyses/${analysis.id}/findings?${params}`,
  );

  return (
    <div className="flex flex-col gap-5">
      <PageTitle
        title="Findings"
        subtitle="Flags raised by this analysis, highest review priority first. Open one to see the evidence and record a decision."
      />
      <Card>
        <div className="flex flex-wrap items-center gap-3 border-b border-line-soft px-5 py-3.5">
          <input
            type="search"
            aria-label="Search findings"
            placeholder="Search invoice or vendor"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            className={`${inputClass} w-64 max-w-full`}
          />
          <select aria-label="Type" value={type} onChange={(e) => setType(e.target.value)} className={inputClass}>
            <option value="">All types</option>
            {Object.entries(TYPE_LABELS)
              .filter(([key]) => key !== "none")
              .map(([key, text]) => (
                <option key={key} value={key}>
                  {text}
                </option>
              ))}
          </select>
          <select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)} className={inputClass}>
            <option value="">Any status</option>
            {Object.entries(STATUS_LABELS).map(([key, text]) => (
              <option key={key} value={key}>
                {text}
              </option>
            ))}
          </select>
          <select
            aria-label="Priority"
            value={severity}
            onChange={(e) => setSeverity(e.target.value)}
            className={inputClass}
          >
            <option value="">Any priority</option>
            <option value="high">High</option>
            <option value="medium">Medium</option>
            <option value="low">Low</option>
          </select>
          <span className="tabular ml-auto text-sm text-ink-soft">{data?.total ?? 0} flags</span>
        </div>
        {error ? (
          <div className="p-5">
            <ErrorBox error={error} retry={reload} />
          </div>
        ) : loading && !data ? (
          <Loading what="Loading findings" />
        ) : !data || data.total === 0 ? (
          <Empty title="No flags match these filters" />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full">
              <thead>
                <tr className="border-b border-line-soft">
                  <th className={th}>Type</th>
                  <th className={th}>Invoice</th>
                  <th className={th}>Vendor</th>
                  <th className={`${th} text-right`}>Amount at issue</th>
                  <th className={th}>Priority</th>
                  <th className={th}>Found by</th>
                  <th className={th}>Status</th>
                </tr>
              </thead>
              <tbody>
                {data.items.map((finding) => (
                  <tr key={finding.id} className="border-b border-line-soft last:border-0 hover:bg-canvas">
                    <td className={td}>
                      <Link href={`/findings?id=${finding.id}`} className="font-medium text-teal hover:underline">
                        {label(TYPE_LABELS, finding.type)}
                      </Link>
                    </td>
                    <td className={`${td} font-mono text-xs`}>{finding.invoice_id}</td>
                    <td className={td}>{finding.vendor_name ?? finding.vendor_id}</td>
                    <td className={`${td} tabular whitespace-nowrap text-right`}>
                      {finding.amount_display ?? <span className="text-ink-faint">not quantified</span>}
                    </td>
                    <td className={td}>
                      <SeverityBadge severity={finding.severity} />
                    </td>
                    <td className={`${td} text-ink-soft`}>{label(METHOD_LABELS, finding.detection_method)}</td>
                    <td className={td}>
                      <StatusBadge status={finding.status} />
                    </td>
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

function ReviewPanel({
  finding,
  reviews,
  onSaved,
}: {
  finding: Finding;
  reviews: Review[];
  onSaved: () => void;
}) {
  const [storedName, storeName] = useStored(REVIEWER_KEY);
  const [typed, setTyped] = useState<string | null>(null);
  const reviewer = typed ?? storedName ?? "";
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function decide(decision: string) {
    if (!reviewer.trim()) {
      setError("Enter your name so the decision is attributed.");
      return;
    }
    setBusy(decision);
    setError(null);
    try {
      await post(`/api/findings/${finding.id}/reviews`, { decision, reviewer, note });
      storeName(reviewer.trim());
      setNote("");
      onSaved();
    } catch (failure) {
      setError(errorText(failure));
    } finally {
      setBusy(null);
    }
  }

  return (
    <Card>
      <CardHeader title="Reviewer decision" hint="Every decision is kept in the history below." />
      <div className="flex flex-col gap-3 px-5 py-4">
        <div className="flex flex-wrap gap-3">
          <label className="flex flex-col gap-1 text-xs font-medium text-ink-soft">
            Your name
            <input
              value={reviewer}
              onChange={(event) => setTyped(event.target.value)}
              className={`${inputClass} w-56`}
              maxLength={80}
            />
          </label>
          <label className="flex min-w-64 flex-1 flex-col gap-1 text-xs font-medium text-ink-soft">
            Note (optional)
            <input
              value={note}
              onChange={(event) => setNote(event.target.value)}
              className={inputClass}
              maxLength={2000}
            />
          </label>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" busy={busy === "confirmed"} disabled={busy !== null} onClick={() => decide("confirmed")}>
            Confirm
          </Button>
          <Button busy={busy === "dismissed"} disabled={busy !== null} onClick={() => decide("dismissed")}>
            Dismiss
          </Button>
          <Button
            busy={busy === "needs_investigation"}
            disabled={busy !== null}
            onClick={() => decide("needs_investigation")}
          >
            Needs investigation
          </Button>
          {finding.status !== "open" ? (
            <Button variant="ghost" busy={busy === "open"} disabled={busy !== null} onClick={() => decide("open")}>
              Reopen
            </Button>
          ) : null}
        </div>
        {error ? <p className="text-sm text-high">{error}</p> : null}
      </div>
      <div className="border-t border-line-soft px-5 py-4">
        <p className="text-xs font-medium uppercase tracking-wide text-ink-faint">Review history</p>
        {reviews.length === 0 ? (
          <p className="mt-2 text-sm text-ink-soft">No decisions yet.</p>
        ) : (
          <ol className="mt-2 flex flex-col gap-2">
            {reviews.map((review) => (
              <li key={review.id} className="text-sm">
                <span className="font-medium text-ink">{review.reviewer}</span>
                <span className="text-ink-soft">
                  {" "}
                  changed {label(STATUS_LABELS, review.previous_status).toLowerCase()} to{" "}
                  {label(STATUS_LABELS, review.decision).toLowerCase()} on {dateTime(review.created_at)}
                </span>
                {review.note ? <p className="text-ink-soft">“{review.note}”</p> : null}
              </li>
            ))}
          </ol>
        )}
      </div>
    </Card>
  );
}

function Detail({ findingId }: { findingId: string }) {
  const { data, error, loading, reload } = useApi<FindingDetail>(`/api/findings/${findingId}`);
  const { refresh } = useWorkspace();
  if (loading) return <Loading what="Loading finding" />;
  if (error || !data) return <ErrorBox error={error ?? "No data"} retry={reload} />;
  const { finding } = data;

  return (
    <div className="flex flex-col gap-5">
      <PageTitle
        title={label(TYPE_LABELS, finding.type)}
        subtitle={
          <>
            Invoice <span className="font-mono text-ink">{finding.invoice_id}</span> from{" "}
            {finding.vendor_name ?? finding.vendor_id} (<span className="font-mono">{finding.vendor_id}</span>)
          </>
        }
        action={
          <Link href="/findings" className="text-sm font-medium text-teal hover:underline">
            Back to findings
          </Link>
        }
      />
      <Notice>{data.notice}</Notice>

      <div className="grid gap-5 xl:grid-cols-3">
        <Card className="xl:col-span-2">
          <CardHeader title="What was flagged and why" />
          <div className="flex flex-col gap-4 px-5 py-4">
            <div className="flex flex-wrap items-center gap-2">
              <SeverityBadge severity={finding.severity} />
              <StatusBadge status={finding.status} />
              <Badge>
                Found by: {label(METHOD_LABELS, finding.detection_method)} ·{" "}
                {label(PIPELINE_LABELS, finding.pipeline)} pipeline
              </Badge>
            </div>
            <p className="text-sm leading-relaxed text-ink">{finding.explanation}</p>
            <dl className="grid grid-cols-2 gap-x-6 gap-y-3 text-sm sm:grid-cols-3">
              <div>
                <dt className="text-xs text-ink-faint">Amount at issue</dt>
                <dd className="tabular font-medium">{finding.amount_display ?? "Not quantified"}</dd>
              </div>
              <div>
                <dt className="text-xs text-ink-faint">Related records</dt>
                <dd className="font-mono text-xs">{finding.related_record_ids.join(", ") || "none"}</dd>
              </div>
              <div>
                <dt className="text-xs text-ink-faint">Finding ID</dt>
                <dd className="font-mono text-xs">{finding.finding_id}</dd>
              </div>
            </dl>
            <LinkNote link={data.link} />
          </div>
          <div className="border-t border-line-soft">
            <p className="px-5 pt-4 text-xs font-medium uppercase tracking-wide text-ink-faint">
              Evidence: the exact fields this flag relies on
            </p>
            <div className="overflow-x-auto px-1 pb-3">
              <table className="w-full">
                <thead>
                  <tr>
                    <th className={th}>Record</th>
                    <th className={th}>Field</th>
                    <th className={th}>Value</th>
                  </tr>
                </thead>
                <tbody>
                  {finding.evidence.map((item, index) => (
                    <tr key={index} className="border-t border-line-soft">
                      <td className={td}>
                        {fieldLabel(item.record_type)}{" "}
                        <span className="font-mono text-xs text-ink-soft">{item.record_id}</span>
                      </td>
                      <td className={td}>{fieldLabel(item.field)}</td>
                      <td className={`${td} tabular font-medium`}>{item.value}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </Card>
        <ReviewPanel
          finding={finding}
          reviews={data.reviews}
          onSaved={() => {
            reload();
            refresh();
          }}
        />
      </div>

      <div>
        <h2 className="mb-3 text-sm font-semibold text-ink">
          Source records{" "}
          <span className="font-normal text-ink-soft">
            (cited values are <span className="rounded bg-medium-tint px-1.5 font-medium text-ink">marked</span>)
          </span>
        </h2>
        <Documents documents={data.documents} evidence={finding.evidence} />
      </div>
    </div>
  );
}

function Body({ analysis }: { analysis: Analysis }) {
  const id = useSearchParams().get("id");
  return id ? <Detail key={id} findingId={id} /> : <List analysis={analysis} />;
}

export default function FindingsPage() {
  return <NeedsAnalysis>{(analysis) => <Body key={analysis.id} analysis={analysis} />}</NeedsAnalysis>;
}
