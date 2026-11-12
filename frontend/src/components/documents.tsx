"use client";

import type { Doc, Evidence, Link as RecordLink } from "@/lib/api";
import { LINK_LABELS, fieldLabel, label, percent } from "@/lib/format";

import { Badge, cx } from "./ui";

const NUMERIC = new Set([
  "quantity", "unit_price", "line_total", "quantity_received", "amount", "new_unit_price",
  "subtotal", "tax", "total",
]);

function keyOf(recordType: string, recordId: string, field: string): string {
  return `${recordType}|${recordId}|${field}`;
}

/**
 * Source records side by side. A cell that a finding cites as evidence is
 * marked, so the reviewer can see the exact values the flag rests on.
 */
export function Documents({ documents, evidence = [] }: { documents: Doc[]; evidence?: Evidence[] }) {
  const cited = new Set(evidence.map((item) => keyOf(item.record_type, item.record_id, item.field)));
  const mark = "bg-medium-tint font-semibold text-ink ring-1 ring-inset ring-medium/40";

  return (
    <div className="grid gap-4 xl:grid-cols-2">
      {documents.map((document) => (
        <article key={`${document.kind}-${document.id}`} className="min-w-0 rounded-lg border border-line bg-panel">
          <header className="border-b border-line-soft px-4 py-3">
            <h3 className="text-sm font-semibold text-ink">{document.title}</h3>
            <p className="font-mono text-xs text-ink-faint">{document.id}</p>
          </header>
          {document.fields.length > 0 ? (
            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 px-4 py-3 text-sm">
              {document.fields.map((item) => {
                const isCited = cited.has(keyOf(item.record_type, item.record_id, item.field));
                return (
                  <div key={item.field} className="contents">
                    <dt className="text-ink-faint">{fieldLabel(item.field)}</dt>
                    <dd className="min-w-0">
                      <span className={cx("tabular inline-block max-w-full break-words rounded px-1.5", isCited && mark)}>
                        {item.value || <span className="text-ink-faint">blank</span>}
                      </span>
                    </dd>
                  </div>
                );
              })}
            </dl>
          ) : null}
          {document.tables.map((table) => (
            <div key={table.title} className="border-t border-line-soft">
              <p className="px-4 pt-3 text-xs font-medium uppercase tracking-wide text-ink-faint">{table.title}</p>
              <div className="overflow-x-auto px-2 pb-3">
                <table className="w-full text-sm">
                  <thead>
                    <tr>
                      <th className="px-2 py-1.5 text-left text-xs font-medium text-ink-faint">#</th>
                      {table.columns.map((column) => (
                        <th
                          key={column}
                          className={cx(
                            "px-2 py-1.5 text-xs font-medium text-ink-faint",
                            NUMERIC.has(column) ? "text-right" : "text-left",
                          )}
                        >
                          {fieldLabel(column)}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {table.rows.map((row) => (
                      <tr key={row.record_id} className="border-t border-line-soft">
                        <td className="px-2 py-1.5 font-mono text-xs text-ink-faint">{row.label}</td>
                        {table.columns.map((column) => {
                          const isCited = cited.has(keyOf(table.record_type, row.record_id, column));
                          return (
                            <td
                              key={column}
                              className={cx("tabular px-2 py-1.5", NUMERIC.has(column) ? "text-right" : "text-left")}
                            >
                              <span className={cx("inline-block rounded px-1.5", isCited && mark)}>
                                {row.cells[column]}
                              </span>
                            </td>
                          );
                        })}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ))}
        </article>
      ))}
    </div>
  );
}

export function LinkNote({ link }: { link: RecordLink | null }) {
  if (!link) {
    return (
      <p className="text-sm text-ink-soft">
        <Badge tone="medium">No PO linked</Badge>
        <span className="ml-2">No purchase order could be matched to this invoice.</span>
      </p>
    );
  }
  return (
    <p className="text-sm text-ink-soft">
      <Badge tone={link.certain ? "good" : "medium"}>{link.certain ? "Certain link" : "Uncertain link"}</Badge>
      <span className="ml-2">
        Linked to <span className="font-mono text-ink">{link.target_id}</span> by{" "}
        {label(LINK_LABELS, link.method).toLowerCase()}, confidence {percent(link.confidence, 0)}.
        {link.certain ? "" : " This link was inferred and is not an established fact."}
      </span>
    </p>
  );
}
