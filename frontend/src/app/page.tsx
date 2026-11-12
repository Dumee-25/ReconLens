"use client";

import Link from "next/link";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";

import { NeedsAnalysis } from "@/components/shell";
import {
  Card,
  CardHeader,
  ErrorBox,
  Loading,
  Notice,
  PageTitle,
  SeverityBadge,
  Stat,
  StatusBadge,
  td,
  th,
  useApi,
} from "@/components/ui";
import type { Analysis, Overview } from "@/lib/api";
import {
  PIPELINE_LABELS,
  STATUS_LABELS,
  TYPE_LABELS,
  count,
  duration,
  exposureText,
  label,
} from "@/lib/format";

const TEAL = "#0e7c7b";
const NAVY = "#1e3350";
const GRID = "#edf0f4";
const AXIS = { fontSize: 12, fill: "#7b8798" };

function OverviewBody({ analysis }: { analysis: Analysis }) {
  const { data, error, loading, reload } = useApi<Overview>(`/api/analyses/${analysis.id}/overview`);
  if (loading) return <Loading what="Loading overview" />;
  if (error || !data) return <ErrorBox error={error ?? "No data"} retry={reload} />;

  const types = data.by_type.map((group) => ({ name: label(TYPE_LABELS, group.type), Flags: group.findings }));
  const months = data.by_month.map((month) => ({
    month: month.month,
    Invoices: month.invoices,
    "Flagged invoices": month.flagged_invoices,
  }));
  const reviewed = data.findings - data.by_status.open;

  return (
    <div className="flex flex-col gap-6">
      <PageTitle
        title="Overview"
        subtitle={
          <>
            {data.analysis.import.source}, analysed with the{" "}
            {label(PIPELINE_LABELS, data.analysis.pipeline).toLowerCase()} pipeline in{" "}
            {duration(data.analysis.seconds)}
            {data.analysis.model ? ` using ${data.analysis.model}` : ""}. Model cost: USD{" "}
            {data.analysis.cost_usd.toFixed(2)}
            {data.analysis.model ? " (local model, no API fee)" : " (no model calls)"}.
          </>
        }
      />
      <Notice>{data.notice}</Notice>

      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <Stat
          name="Invoices processed"
          value={count(data.invoices)}
          note={`${count(data.record_counts.purchase_orders)} POs, ${count(data.record_counts.goods_receipts)} receipts, ${count(data.record_counts.payments)} payments`}
        />
        <Stat
          name="Invoices flagged"
          value={count(data.flagged_invoices)}
          note={`${count(data.findings)} flags in total`}
        />
        <Stat
          name="Flagged exposure"
          value={exposureText(data.exposure)}
          note="Amount at issue where it can be computed. Not confirmed loss."
        />
        <Stat
          name="Reviewed"
          value={`${count(reviewed)} of ${count(data.findings)}`}
          note={`${data.by_status.confirmed} confirmed, ${data.by_status.dismissed} dismissed, ${data.by_status.needs_investigation} need investigation`}
        />
      </div>

      <div className="grid gap-6 xl:grid-cols-2">
        <Card>
          <CardHeader title="Flags by discrepancy type" />
          <div className="h-72 px-3 py-4">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={types} layout="vertical" margin={{ left: 24, right: 24 }}>
                <CartesianGrid stroke={GRID} horizontal={false} />
                <XAxis type="number" allowDecimals={false} tick={AXIS} axisLine={false} tickLine={false} />
                <YAxis type="category" dataKey="name" width={150} tick={AXIS} axisLine={false} tickLine={false} />
                <Tooltip cursor={{ fill: GRID }} />
                <Bar dataKey="Flags" fill={TEAL} radius={[0, 3, 3, 0]} barSize={16} isAnimationActive={false} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </Card>
        <Card>
          <CardHeader title="Invoices and flagged invoices by month" hint="By invoice date" />
          <div className="h-72 px-3 py-4">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={months} margin={{ left: 0, right: 16 }}>
                <CartesianGrid stroke={GRID} vertical={false} />
                <XAxis dataKey="month" tick={AXIS} axisLine={false} tickLine={false} />
                <YAxis allowDecimals={false} tick={AXIS} axisLine={false} tickLine={false} width={36} />
                <Tooltip cursor={{ fill: GRID }} />
                <Bar dataKey="Invoices" fill="#c9d3df" radius={[3, 3, 0, 0]} barSize={22} isAnimationActive={false} />
                <Line dataKey="Flagged invoices" stroke={NAVY} strokeWidth={2} dot={{ r: 3 }} isAnimationActive={false} />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
        </Card>
      </div>

      <div className="grid gap-6 xl:grid-cols-3">
        <Card className="xl:col-span-2">
          <CardHeader
            title="Highest priority flags"
            hint="Priority is a guide to what to review first. It is not a fraud probability."
            action={
              <Link href="/findings" className="text-sm font-medium text-teal hover:underline">
                All findings
              </Link>
            }
          />
          <div className="overflow-x-auto">
            <table className="w-full">
              <thead>
                <tr className="border-b border-line-soft">
                  <th className={th}>Type</th>
                  <th className={th}>Invoice</th>
                  <th className={th}>Vendor</th>
                  <th className={`${th} text-right`}>Amount at issue</th>
                  <th className={th}>Priority</th>
                  <th className={th}>Status</th>
                </tr>
              </thead>
              <tbody>
                {data.top_findings.map((finding) => (
                  <tr key={finding.id} className="border-b border-line-soft last:border-0 hover:bg-canvas">
                    <td className={td}>
                      <Link href={`/findings?id=${finding.id}`} className="font-medium text-teal hover:underline">
                        {label(TYPE_LABELS, finding.type)}
                      </Link>
                    </td>
                    <td className={`${td} font-mono text-xs`}>{finding.invoice_id}</td>
                    <td className={td}>{finding.vendor_name ?? finding.vendor_id}</td>
                    <td className={`${td} tabular text-right`}>{finding.amount_display ?? "not quantified"}</td>
                    <td className={td}>
                      <SeverityBadge severity={finding.severity} />
                    </td>
                    <td className={td}>
                      <StatusBadge status={finding.status} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>

        <div className="flex flex-col gap-6">
          <Card>
            <CardHeader title="Review status" />
            <ul className="px-5 py-3 text-sm">
              {Object.entries(data.by_status).map(([status, value]) => (
                <li key={status} className="flex items-center justify-between py-1.5">
                  <span className="text-ink-soft">{label(STATUS_LABELS, status)}</span>
                  <span className="tabular font-medium">{value}</span>
                </li>
              ))}
              <li className="mt-1 flex items-center justify-between border-t border-line-soft pt-2.5">
                <span className="text-ink-soft">Confirmed exposure</span>
                <span className="tabular font-medium">{exposureText(data.confirmed_exposure)}</span>
              </li>
            </ul>
          </Card>
          <Card>
            <CardHeader title="Vendors with the most flags" />
            <ul className="px-5 py-3 text-sm">
              {data.by_vendor.slice(0, 6).map((vendor) => (
                <li key={vendor.vendor_id} className="flex items-center justify-between gap-3 py-1.5">
                  <span className="min-w-0 truncate text-ink-soft">{vendor.vendor_name ?? vendor.vendor_id}</span>
                  <span className="tabular whitespace-nowrap font-medium">
                    {vendor.findings} · {exposureText(vendor.exposure)}
                  </span>
                </li>
              ))}
            </ul>
          </Card>
        </div>
      </div>
    </div>
  );
}

export default function OverviewPage() {
  return <NeedsAnalysis>{(analysis) => <OverviewBody key={analysis.id} analysis={analysis} />}</NeedsAnalysis>;
}
