"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";

import { Documents, LinkNote } from "@/components/documents";
import { NeedsAnalysis } from "@/components/shell";
import {
  Badge,
  Button,
  Card,
  CardHeader,
  Empty,
  ErrorBox,
  Loading,
  PageTitle,
  SeverityBadge,
  StatusBadge,
  inputClass,
  td,
  th,
  useApi,
} from "@/components/ui";
import type { Analysis, Transaction, TransactionDetail } from "@/lib/api";
import { LINK_LABELS, TYPE_LABELS, label } from "@/lib/format";

const PAGE = 25;

function List({ analysis }: { analysis: Analysis }) {
  const [query, setQuery] = useState("");
  const [search, setSearch] = useState("");
  const [flagged, setFlagged] = useState("all");
  const [link, setLink] = useState("all");
  const [page, setPage] = useState(0);

  useEffect(() => {
    const timer = setTimeout(() => {
      setSearch(query);
      setPage(0);
    }, 250);
    return () => clearTimeout(timer);
  }, [query]);

  const params = new URLSearchParams({
    q: search,
    flagged,
    link,
    limit: String(PAGE),
    offset: String(page * PAGE),
  });
  const { data, error, loading, reload } = useApi<{ total: number; items: Transaction[] }>(
    `/api/analyses/${analysis.id}/transactions?${params}`,
  );
  const total = data?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE));

  return (
    <div className="flex flex-col gap-5">
      <PageTitle
        title="Transactions"
        subtitle="Every invoice in this import, with the purchase order it was linked to and how sure that link is."
      />
      <Card>
        <div className="flex flex-wrap items-center gap-3 border-b border-line-soft px-5 py-3.5">
          <input
            type="search"
            aria-label="Search transactions"
            placeholder="Search invoice, vendor or PO"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            className={`${inputClass} w-72 max-w-full`}
          />
          <select
            aria-label="Flag filter"
            value={flagged}
            onChange={(event) => {
              setFlagged(event.target.value);
              setPage(0);
            }}
            className={inputClass}
          >
            <option value="all">All invoices</option>
            <option value="flagged">Flagged only</option>
            <option value="clear">No flags</option>
          </select>
          <select
            aria-label="PO link filter"
            value={link}
            onChange={(event) => {
              setLink(event.target.value);
              setPage(0);
            }}
            className={inputClass}
          >
            <option value="all">Any PO link</option>
            <option value="certain">Certain link</option>
            <option value="inferred">Inferred link</option>
            <option value="none">No PO linked</option>
          </select>
          <span className="tabular ml-auto text-sm text-ink-soft">{total.toLocaleString("en-US")} invoices</span>
        </div>
        {error ? (
          <div className="p-5">
            <ErrorBox error={error} retry={reload} />
          </div>
        ) : loading && !data ? (
          <Loading what="Loading transactions" />
        ) : total === 0 ? (
          <Empty title="No invoices match these filters" />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full">
              <thead>
                <tr className="border-b border-line-soft">
                  <th className={th}>Invoice</th>
                  <th className={th}>Vendor</th>
                  <th className={th}>Date</th>
                  <th className={`${th} text-right`}>Total</th>
                  <th className={`${th} text-right`}>Paid</th>
                  <th className={th}>Linked PO</th>
                  <th className={th}>Status</th>
                </tr>
              </thead>
              <tbody>
                {data?.items.map((row) => (
                  <tr key={row.invoice_id} className="border-b border-line-soft last:border-0 hover:bg-canvas">
                    <td className={td}>
                      <Link
                        href={`/transactions?invoice=${encodeURIComponent(row.invoice_id)}`}
                        className="font-medium text-teal hover:underline"
                      >
                        {row.invoice_number}
                      </Link>
                      <div className="font-mono text-xs text-ink-faint">{row.invoice_id}</div>
                    </td>
                    <td className={td}>{row.vendor_name}</td>
                    <td className={`${td} tabular whitespace-nowrap`}>{row.invoice_date}</td>
                    <td className={`${td} tabular whitespace-nowrap text-right`}>{row.total_display}</td>
                    <td className={`${td} tabular whitespace-nowrap text-right`}>{row.paid_display}</td>
                    <td className={td}>
                      {row.linked_po_id ? (
                        <>
                          <span className="font-mono text-xs">{row.linked_po_id}</span>
                          <div className="text-xs text-ink-faint">{label(LINK_LABELS, row.link_method)}</div>
                        </>
                      ) : (
                        <Badge tone="medium">None</Badge>
                      )}
                    </td>
                    <td className={td}>
                      {row.finding_count > 0 ? (
                        <div className="flex flex-wrap items-center gap-1.5">
                          <SeverityBadge severity={row.top_severity} />
                          <span className="text-xs text-ink-soft">
                            {row.finding_types.map((type) => label(TYPE_LABELS, type)).join(", ")}
                          </span>
                        </div>
                      ) : (
                        <Badge tone="good">No flags</Badge>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {total > PAGE ? (
          <div className="flex items-center justify-end gap-3 border-t border-line-soft px-5 py-3 text-sm text-ink-soft">
            <span className="tabular">
              Page {page + 1} of {pages}
            </span>
            <Button disabled={page === 0} onClick={() => setPage(page - 1)}>
              Previous
            </Button>
            <Button disabled={page + 1 >= pages} onClick={() => setPage(page + 1)}>
              Next
            </Button>
          </div>
        ) : null}
      </Card>
    </div>
  );
}

function Detail({ analysis, invoiceId }: { analysis: Analysis; invoiceId: string }) {
  const { data, error, loading, reload } = useApi<TransactionDetail>(
    `/api/analyses/${analysis.id}/transactions/${encodeURIComponent(invoiceId)}`,
  );
  return (
    <div className="flex flex-col gap-5">
      <PageTitle
        title={`Invoice ${invoiceId}`}
        subtitle="The invoice beside the purchase order, goods receipts and payments it is compared against."
        action={
          <Link href="/transactions" className="text-sm font-medium text-teal hover:underline">
            Back to transactions
          </Link>
        }
      />
      {loading ? <Loading what="Loading records" /> : null}
      {error ? <ErrorBox error={error} retry={reload} /> : null}
      {data ? (
        <>
          <Card className="px-5 py-4">
            <LinkNote link={data.link} />
          </Card>
          <Card>
            <CardHeader title={data.findings.length ? "Flags on this invoice" : "No flags on this invoice"} />
            {data.findings.length ? (
              <ul>
                {data.findings.map((finding) => (
                  <li key={finding.id} className="border-b border-line-soft px-5 py-3.5 last:border-0">
                    <div className="flex flex-wrap items-center gap-2">
                      <Link href={`/findings?id=${finding.id}`} className="text-sm font-medium text-teal hover:underline">
                        {label(TYPE_LABELS, finding.type)}
                      </Link>
                      <SeverityBadge severity={finding.severity} />
                      <StatusBadge status={finding.status} />
                      {finding.amount_display ? (
                        <span className="tabular text-sm text-ink-soft">{finding.amount_display} at issue</span>
                      ) : null}
                    </div>
                    <p className="mt-1.5 text-sm text-ink-soft">{finding.explanation}</p>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="px-5 py-4 text-sm text-ink-soft">
                This pipeline raised nothing here. That is not a guarantee the invoice is correct.
              </p>
            )}
          </Card>
          <Documents documents={data.documents} evidence={data.findings.flatMap((finding) => finding.evidence)} />
        </>
      ) : null}
    </div>
  );
}

function Body({ analysis }: { analysis: Analysis }) {
  const invoice = useSearchParams().get("invoice");
  return invoice ? (
    <Detail key={invoice} analysis={analysis} invoiceId={invoice} />
  ) : (
    <List analysis={analysis} />
  );
}

export default function TransactionsPage() {
  return <NeedsAnalysis>{(analysis) => <Body key={analysis.id} analysis={analysis} />}</NeedsAnalysis>;
}
