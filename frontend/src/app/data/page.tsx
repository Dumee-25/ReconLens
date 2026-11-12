"use client";

import { useRouter } from "next/navigation";
import { useRef, useState } from "react";

import { useWorkspace } from "@/components/shell";
import {
  Badge,
  Button,
  Card,
  CardHeader,
  Empty,
  ErrorBox,
  Loading,
  PageTitle,
  Progress,
  errorText,
  inputClass,
  td,
  th,
  useApi,
} from "@/components/ui";
import { ApiError, api, post } from "@/lib/api";
import type { Analysis, ImportIssue, ImportRun, LlmStatus } from "@/lib/api";
import { PIPELINE_LABELS, count, dateTime, duration, label } from "@/lib/format";

type Template = {
  files: { name: string; required: boolean; required_columns: string[]; optional_columns: string[] }[];
};

function Issues({ issues }: { issues: ImportIssue[] }) {
  if (issues.length === 0) return null;
  return (
    <div className="rounded-md border border-medium/30 bg-medium-tint px-4 py-3 text-sm text-ink">
      <p className="font-medium">
        {issues.length} {issues.length === 1 ? "row or file was" : "rows or files were"} not imported
      </p>
      <ul className="mt-1.5 max-h-48 list-disc overflow-y-auto pl-5 text-ink-soft">
        {issues.slice(0, 100).map((issue, index) => (
          <li key={index}>
            <span className="font-mono text-xs">
              {issue.file}
              {issue.row ? `, line ${issue.row}` : ""}
            </span>
            : {issue.message}
          </li>
        ))}
      </ul>
    </div>
  );
}

export default function DataPage() {
  const router = useRouter();
  const workspace = useWorkspace();
  const imports = useApi<ImportRun[]>("/api/imports");
  const template = useApi<Template>("/api/imports/template");
  const llm = useApi<LlmStatus>("/api/llm/status");
  const fileInput = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [issues, setIssues] = useState<ImportIssue[]>([]);
  const [message, setMessage] = useState<string | null>(null);
  const [pipelines, setPipelines] = useState<Record<number, string>>({});

  function begin(what: string) {
    setBusy(what);
    setError(null);
    setIssues([]);
    setMessage(null);
  }

  async function analyse(importId: number, pipeline: string, thenOpen: boolean) {
    const analysis = await post<Analysis>(`/api/imports/${importId}/analyses`, { pipeline });
    workspace.refresh();
    if (analysis.status === "failed") {
      throw new Error(analysis.error ?? "The analysis failed.");
    }
    if (analysis.status === "completed") {
      workspace.select(analysis.id);
      if (thenOpen) router.push("/");
      else setMessage(`Analysis finished: ${analysis.finding_count ?? "some"} flags. It is now selected.`);
    } else {
      setMessage("The analysis is running in the background. Its progress is shown below.");
    }
  }

  async function loadDemo() {
    begin("demo");
    try {
      const imported = await post<ImportRun>("/api/imports/demo");
      imports.reload();
      await analyse(imported.id, "rules", true);
    } catch (failure) {
      setError(errorText(failure));
    } finally {
      setBusy(null);
    }
  }

  async function upload(files: FileList | null) {
    if (!files || files.length === 0) return;
    begin("upload");
    const form = new FormData();
    Array.from(files).forEach((file) => form.append("files", file, file.name));
    try {
      const imported = await api<ImportRun>("/api/imports", { method: "POST", body: form });
      setIssues(imported.issues ?? []);
      const ignored = imported.ignored_files?.length ? ` Ignored: ${imported.ignored_files.join(", ")}.` : "";
      setMessage(`Imported ${count(imported.record_counts.invoices)} invoices.${ignored} Choose a pipeline below to analyse it.`);
      imports.reload();
    } catch (failure) {
      setError(errorText(failure));
      if (failure instanceof ApiError && failure.detail && typeof failure.detail === "object") {
        const detail = failure.detail as { issues?: ImportIssue[] };
        setIssues(detail.issues ?? []);
      }
    } finally {
      setBusy(null);
      if (fileInput.current) fileInput.current.value = "";
    }
  }

  async function run(importId: number) {
    const pipeline = pipelines[importId] ?? "rules";
    begin(`analyse-${importId}`);
    try {
      await analyse(importId, pipeline, false);
    } catch (failure) {
      setError(errorText(failure));
    } finally {
      setBusy(null);
    }
  }

  const modelReady = llm.data?.reachable && llm.data.model_available;

  return (
    <div className="flex flex-col gap-6">
      <PageTitle
        title="Data"
        subtitle="Load records, then analyse them. Use synthetic or authorised data only: the model pipelines send record contents to the configured model."
      />

      <div className="grid gap-5 lg:grid-cols-2">
        <Card>
          <CardHeader title="Demo dataset" hint="120 synthetic invoices with purchase orders, receipts and payments." />
          <div className="flex flex-col gap-3 px-5 py-4">
            <p className="text-sm text-ink-soft">
              Loads the bundled sample and analyses it with the rules pipeline, which needs no model and takes under a
              second.
            </p>
            <div>
              <Button variant="primary" busy={busy === "demo"} disabled={busy !== null} onClick={loadDemo}>
                Load demo dataset and analyse
              </Button>
            </div>
          </div>
        </Card>
        <Card>
          <CardHeader title="Upload CSV files" hint="Select all the files of one dataset together." />
          <div className="flex flex-col gap-3 px-5 py-4">
            <input
              ref={fileInput}
              type="file"
              accept=".csv,text/csv"
              multiple
              aria-label="CSV files"
              disabled={busy !== null}
              onChange={(event) => upload(event.target.files)}
              className="text-sm text-ink-soft file:mr-3 file:rounded-md file:border file:border-line file:bg-panel file:px-3.5 file:py-2 file:text-sm file:font-medium file:text-ink"
            />
            {busy === "upload" ? <Loading what="Importing and validating" /> : null}
            <details className="text-sm text-ink-soft">
              <summary className="cursor-pointer font-medium text-teal">Expected files and columns</summary>
              <ul className="mt-2 flex flex-col gap-1.5">
                {template.data?.files.map((file) => (
                  <li key={file.name}>
                    <span className="font-mono text-xs text-ink">{file.name}</span>
                    {file.required ? "" : " (optional)"}: {file.required_columns.join(", ")}
                    {file.optional_columns.length ? `; optional: ${file.optional_columns.join(", ")}` : ""}
                  </li>
                ))}
              </ul>
              <p className="mt-2">Amounts are decimal numbers in the row’s currency. Dates are YYYY-MM-DD.</p>
            </details>
          </div>
        </Card>
      </div>

      {error ? <ErrorBox error={error} /> : null}
      {message ? (
        <p role="status" className="rounded-md border border-good/30 bg-good-tint px-4 py-3 text-sm text-good">
          {message}
        </p>
      ) : null}
      <Issues issues={issues} />

      <Card>
        <CardHeader
          title="Imports"
          hint={
            llm.data
              ? modelReady
                ? `Model pipelines use ${llm.data.model} at ${llm.data.base_url}.`
                : llm.data.reachable
                  ? `The model server answers but ${llm.data.model} is not installed, so hybrid and LLM-only will fail.`
                  : `No model server at ${llm.data.base_url}, so hybrid and LLM-only will fail. Rules need no model.`
              : undefined
          }
        />
        {imports.loading ? (
          <Loading what="Loading imports" />
        ) : imports.error ? (
          <div className="p-5">
            <ErrorBox error={imports.error} retry={imports.reload} />
          </div>
        ) : !imports.data?.length ? (
          <Empty title="Nothing imported yet">Load the demo dataset or upload CSV files above.</Empty>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full">
              <thead>
                <tr className="border-b border-line-soft">
                  <th className={th}>Import</th>
                  <th className={th}>Imported</th>
                  <th className={`${th} text-right`}>Invoices</th>
                  <th className={th}>Status</th>
                  <th className={th}>Analyse</th>
                </tr>
              </thead>
              <tbody>
                {imports.data.map((row) => (
                  <tr key={row.id} className="border-b border-line-soft last:border-0">
                    <td className={td}>
                      <div className="font-medium">{row.source}</div>
                      <div className="font-mono text-xs text-ink-faint">checksum {row.checksum.slice(0, 12)}</div>
                    </td>
                    <td className={`${td} whitespace-nowrap`}>{dateTime(row.imported_at)}</td>
                    <td className={`${td} tabular text-right`}>{count(row.record_counts.invoices)}</td>
                    <td className={td}>
                      {row.issue_count > 0 ? (
                        <Badge tone="medium">{row.issue_count} rows skipped</Badge>
                      ) : (
                        <Badge tone="good">Clean</Badge>
                      )}
                    </td>
                    <td className={td}>
                      <div className="flex items-center gap-2">
                        <select
                          aria-label={`Pipeline for import ${row.id}`}
                          value={pipelines[row.id] ?? "rules"}
                          onChange={(event) => setPipelines({ ...pipelines, [row.id]: event.target.value })}
                          className={inputClass}
                        >
                          <option value="rules">Rules (instant)</option>
                          <option value="hybrid">Hybrid (needs the model)</option>
                          <option value="llm">LLM-only (needs the model, slow)</option>
                        </select>
                        <Button busy={busy === `analyse-${row.id}`} disabled={busy !== null} onClick={() => run(row.id)}>
                          Analyse
                        </Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card>
        <CardHeader title="Analyses" hint="Each run of a pipeline over an import. Failed runs are kept so nothing is hidden." />
        {workspace.analyses.length === 0 ? (
          <Empty title="No analyses yet" />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full">
              <thead>
                <tr className="border-b border-line-soft">
                  <th className={th}>Analysis</th>
                  <th className={th}>Pipeline</th>
                  <th className={th}>Started</th>
                  <th className={th}>Status</th>
                  <th className={`${th} text-right`}>Flags</th>
                  <th className={`${th} text-right`}>Time</th>
                  <th className={th}></th>
                </tr>
              </thead>
              <tbody>
                {workspace.analyses.map((row) => (
                  <tr key={row.id} className="border-b border-line-soft last:border-0">
                    <td className={td}>
                      #{row.id} · {row.import.is_demo ? "Demo dataset" : `Import ${row.import.id}`}
                    </td>
                    <td className={td}>
                      {label(PIPELINE_LABELS, row.pipeline)}
                      {row.model ? <span className="text-xs text-ink-faint"> · {row.model}</span> : null}
                    </td>
                    <td className={`${td} whitespace-nowrap`}>{dateTime(row.started_at)}</td>
                    <td className={td}>
                      {row.status === "running" ? (
                        <Progress done={row.progress_done} total={row.progress_total} />
                      ) : row.status === "failed" ? (
                        <div>
                          <Badge tone="high">Failed</Badge>
                          <p className="mt-1 max-w-md break-words text-xs text-high">{row.error}</p>
                        </div>
                      ) : (
                        <div>
                          <Badge tone="good">Completed</Badge>
                          {row.failed_invoice_ids.length > 0 ? (
                            <p className="mt-1 text-xs text-medium">
                              {row.failed_invoice_ids.length} invoices had a failed model call and kept their rules
                              result.
                            </p>
                          ) : null}
                        </div>
                      )}
                    </td>
                    <td className={`${td} tabular text-right`}>{row.status === "completed" ? row.finding_count : ""}</td>
                    <td className={`${td} tabular whitespace-nowrap text-right`}>{duration(row.seconds)}</td>
                    <td className={`${td} text-right`}>
                      {row.status === "completed" ? (
                        workspace.analysis?.id === row.id ? (
                          <Badge tone="teal">Selected</Badge>
                        ) : (
                          <Button variant="ghost" onClick={() => workspace.select(row.id)}>
                            Select
                          </Button>
                        )
                      ) : null}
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
