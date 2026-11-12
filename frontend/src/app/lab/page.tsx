"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useMemo, useState } from "react";
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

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
  Progress,
  errorText,
  inputClass,
  td,
  th,
  useApi,
} from "@/components/ui";
import { post } from "@/lib/api";
import type { ExperimentDetail, ExperimentRun, LabDataset, LlmStatus, Metric } from "@/lib/api";
import { PIPELINE_LABELS, TYPE_LABELS, count, dateTime, duration, fieldLabel, label, percent } from "@/lib/format";

type Listing = { notice: string; datasets: LabDataset[]; runs: ExperimentRun[] };

const GRID = "#edf0f4";
const AXIS = { fontSize: 12, fill: "#7b8798" };
const ORDER: Record<string, number> = { rules: 0, hybrid: 1, llm: 2 };

function withInterval(metric: Metric | null): string {
  if (!metric || metric.value === null) return "n/a";
  if (metric.ci95_low === null || metric.ci95_high === null) return percent(metric.value);
  return `${percent(metric.value)} (${(metric.ci95_low * 100).toFixed(1)} to ${(metric.ci95_high * 100).toFixed(1)})`;
}

function setKey(run: ExperimentRun): string {
  return `${run.dataset_checksum}|${run.sample ? run.sample.size : "all"}`;
}

function setName(run: ExperimentRun): string {
  const size = `${count(run.invoices)} invoices`;
  const sample = run.sample ? `, random sample of ${run.sample.size}` : "";
  if (run.held_out_split) return `Held-out test split (${size})`;
  if (/[\\/]dev$/.test(run.dataset_path)) return `Development split (${size}${sample})`;
  if (/demo$/.test(run.dataset_path)) return `Demo dataset (${size}${sample})`;
  return `${run.dataset_path} (${size}${sample})`;
}

function runName(run: ExperimentRun): string {
  const seed = run.llm_seed === null ? "" : `, seed ${run.llm_seed}`;
  return `${label(PIPELINE_LABELS, run.pipeline)}${seed}`;
}

function Launch({ datasets, onStarted }: { datasets: LabDataset[]; onStarted: () => void }) {
  const status = useApi<LlmStatus>("/api/llm/status");
  const [pipeline, setPipeline] = useState("rules");
  const [dataset, setDataset] = useState("demo");
  const [sample, setSample] = useState("");
  const [seed, setSeed] = useState("0");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const needsModel = pipeline !== "rules";
  const modelReady = status.data?.reachable && status.data.model_available;

  async function launch() {
    setBusy(true);
    setError(null);
    try {
      await post("/api/experiments", {
        pipeline,
        dataset,
        sample: sample.trim() === "" ? null : Number(sample),
        llm_seed: Number(seed) || 0,
      });
      onStarted();
    } catch (failure) {
      setError(errorText(failure));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <CardHeader
        title="Launch a benchmark run"
        hint="Runs on labelled development data and is scored by code against the labels. The held-out test split cannot be run from here."
      />
      <div className="flex flex-wrap items-end gap-4 px-5 py-4">
        <label className="flex flex-col gap-1 text-xs font-medium text-ink-soft">
          Pipeline
          <select value={pipeline} onChange={(e) => setPipeline(e.target.value)} className={inputClass}>
            <option value="rules">Rules</option>
            <option value="hybrid">Hybrid</option>
            <option value="llm">LLM-only</option>
          </select>
        </label>
        <label className="flex flex-col gap-1 text-xs font-medium text-ink-soft">
          Dataset
          <select value={dataset} onChange={(e) => setDataset(e.target.value)} className={inputClass}>
            {datasets.map((item) => (
              <option key={item.key} value={item.key}>
                {item.name}
              </option>
            ))}
          </select>
        </label>
        <label className="flex flex-col gap-1 text-xs font-medium text-ink-soft">
          Sample size (optional)
          <input
            inputMode="numeric"
            placeholder="All invoices"
            value={sample}
            onChange={(e) => setSample(e.target.value)}
            className={`${inputClass} tabular w-36`}
          />
        </label>
        {needsModel ? (
          <label className="flex flex-col gap-1 text-xs font-medium text-ink-soft">
            Model seed
            <input
              inputMode="numeric"
              value={seed}
              onChange={(e) => setSeed(e.target.value)}
              className={`${inputClass} tabular w-24`}
            />
          </label>
        ) : null}
        <Button variant="primary" busy={busy} onClick={launch}>
          Launch run
        </Button>
      </div>
      {needsModel ? (
        <p className="px-5 pb-4 text-sm text-ink-soft">
          {status.data
            ? modelReady
              ? `Uses ${status.data.model} at ${status.data.base_url}. On a laptop GPU expect roughly 15 seconds per invoice the model reviews, so try a small sample first.`
              : `The model is not available at ${status.data.base_url} (${status.data.reachable ? `${status.data.model} is not installed` : "no server answering"}). The run will fail and say so.`
            : "Checking the model server…"}
        </p>
      ) : null}
      {error ? (
        <div className="px-5 pb-4">
          <ErrorBox error={error} />
        </div>
      ) : null}
    </Card>
  );
}

function Compare({ runs }: { runs: ExperimentRun[] }) {
  const sets = useMemo(() => {
    const found = new Map<string, { name: string; heldOut: boolean; runs: ExperimentRun[] }>();
    for (const run of runs) {
      if (run.status !== "completed") continue;
      const key = setKey(run);
      if (!found.has(key)) found.set(key, { name: setName(run), heldOut: run.held_out_split, runs: [] });
      found.get(key)?.runs.push(run);
    }
    return [...found.entries()].sort((a, b) => Number(b[1].heldOut) - Number(a[1].heldOut));
  }, [runs]);
  const [chosen, setChosen] = useState<string | null>(null);
  const active = sets.find(([key]) => key === chosen) ?? sets[0];
  if (!active) return null;
  const [, group] = active;
  const ordered = [...group.runs].sort(
    (a, b) => ORDER[a.pipeline] - ORDER[b.pipeline] || a.started_at.localeCompare(b.started_at),
  );
  const chart = ordered.map((run) => ({
    name: runName(run),
    Precision: run.precision?.value === null || !run.precision ? 0 : +(run.precision.value * 100).toFixed(1),
    Recall: run.recall?.value === null || !run.recall ? 0 : +(run.recall.value * 100).toFixed(1),
    F1: run.f1?.value === null || !run.f1 ? 0 : +(run.f1.value * 100).toFixed(1),
  }));

  return (
    <Card>
      <CardHeader
        title="Compare runs on the same data"
        hint={
          group.heldOut
            ? "Held-out data: scored once, after every pipeline was frozen. These are the benchmark figures."
            : "Development data: the pipelines were tuned on it, so these figures flatter them."
        }
        action={
          <select
            aria-label="Dataset to compare"
            value={active[0]}
            onChange={(e) => setChosen(e.target.value)}
            className={inputClass}
          >
            {sets.map(([key, item]) => (
              <option key={key} value={key}>
                {item.name}
              </option>
            ))}
          </select>
        }
      />
      <div className="h-72 px-3 py-4">
        <ResponsiveContainer width="100%" height="100%">
          <BarChart data={chart} margin={{ left: 0, right: 16 }}>
            <CartesianGrid stroke={GRID} vertical={false} />
            <XAxis dataKey="name" tick={AXIS} axisLine={false} tickLine={false} interval={0} />
            <YAxis domain={[0, 100]} unit="%" tick={AXIS} axisLine={false} tickLine={false} width={44} />
            <Tooltip cursor={{ fill: GRID }} formatter={(value) => `${value}%`} />
            <Legend wrapperStyle={{ fontSize: 12 }} />
            <Bar dataKey="Precision" fill="#0e7c7b" radius={[3, 3, 0, 0]} isAnimationActive={false} />
            <Bar dataKey="Recall" fill="#1e3350" radius={[3, 3, 0, 0]} isAnimationActive={false} />
            <Bar dataKey="F1" fill="#9fb3c8" radius={[3, 3, 0, 0]} isAnimationActive={false} />
          </BarChart>
        </ResponsiveContainer>
      </div>
      <div className="overflow-x-auto border-t border-line-soft">
        <table className="w-full">
          <thead>
            <tr className="border-b border-line-soft">
              <th className={th}>Run</th>
              <th className={th}>Precision (95% CI)</th>
              <th className={th}>Recall (95% CI)</th>
              <th className={`${th} text-right`}>Caught</th>
              <th className={`${th} text-right`}>False alarms</th>
              <th className={`${th} text-right`}>Missed</th>
              <th className={`${th} text-right`}>Model calls</th>
              <th className={`${th} text-right`}>Tokens in / out</th>
              <th className={`${th} text-right`}>Time</th>
              <th className={`${th} text-right`}>API cost</th>
            </tr>
          </thead>
          <tbody>
            {ordered.map((run) => (
              <tr key={run.run_id} className="border-b border-line-soft last:border-0 hover:bg-canvas">
                <td className={td}>
                  <Link href={`/lab?run=${encodeURIComponent(run.run_id)}`} className="font-medium text-teal hover:underline">
                    {runName(run)}
                  </Link>
                  <div className="text-xs text-ink-faint">
                    {run.model ?? "no model"} · {dateTime(run.started_at)}
                    {run.origin === "local" ? " · launched here" : ""}
                  </div>
                </td>
                <td className={`${td} tabular whitespace-nowrap`}>{withInterval(run.precision)}</td>
                <td className={`${td} tabular whitespace-nowrap`}>{withInterval(run.recall)}</td>
                <td className={`${td} tabular text-right`}>{count(run.true_positives)}</td>
                <td className={`${td} tabular text-right`}>{count(run.false_positives)}</td>
                <td className={`${td} tabular text-right`}>{count(run.false_negatives)}</td>
                <td className={`${td} tabular text-right`}>
                  {run.model_calls === null ? "0" : count(run.model_calls)}
                  {run.replies_from_cache ? (
                    <div className="text-xs text-ink-faint">+{count(run.replies_from_cache)} cached</div>
                  ) : null}
                </td>
                <td className={`${td} tabular whitespace-nowrap text-right`}>
                  {run.input_tokens === null ? "none" : `${count(run.input_tokens)} / ${count(run.output_tokens)}`}
                </td>
                <td className={`${td} tabular whitespace-nowrap text-right`}>{duration(run.seconds)}</td>
                <td className={`${td} tabular whitespace-nowrap text-right`}>USD {run.cost_usd.toFixed(2)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p className="border-t border-line-soft px-5 py-3 text-xs leading-relaxed text-ink-faint">
        Model runs used a local model, so the API cost is zero; token counts are recorded so a paid API can be
        estimated. A run that resumed from cached replies took less time than a fresh run would.
      </p>
    </Card>
  );
}

function Active({ runs }: { runs: ExperimentRun[] }) {
  const shown = runs.filter((run) => run.status !== "completed");
  if (shown.length === 0) return null;
  return (
    <Card>
      <CardHeader title="Running and failed runs" hint="A failed run is shown, never scored." />
      <ul>
        {shown.map((run) => (
          <li key={run.run_id} className="flex flex-wrap items-center gap-3 border-b border-line-soft px-5 py-3 text-sm last:border-0">
            <span className="font-medium">{runName(run)}</span>
            <span className="text-ink-faint">{dateTime(run.started_at)}</span>
            {run.status === "running" ? (
              <Progress done={run.progress_done} total={run.progress_total} />
            ) : (
              <>
                <Badge tone="high">Failed</Badge>
                <span className="min-w-0 break-words text-high">{run.error}</span>
              </>
            )}
          </li>
        ))}
      </ul>
    </Card>
  );
}

function Drilldown({ runId }: { runId: string }) {
  const { data, error, loading, reload } = useApi<ExperimentDetail>(`/api/experiments/${encodeURIComponent(runId)}`);
  const [open, setOpen] = useState<string | null>(null);
  if (loading) return <Loading what="Loading run" />;
  if (error || !data) return <ErrorBox error={error ?? "No data"} retry={reload} />;
  const scenarios = Object.entries(data.metrics.by_scenario).filter(
    ([, row]) => row.wrongly_flagged > 0 || (row.has_anomaly && (row.caught ?? 0) < row.invoices),
  );

  return (
    <div className="flex flex-col gap-6">
      <PageTitle
        title={`${runName(data)} on the ${setName(data).toLowerCase()}`}
        subtitle={
          <>
            <span className="font-mono text-xs">{data.run_id}</span> · {data.model ?? "no model"} ·{" "}
            {dateTime(data.started_at)} · {duration(data.seconds)}
          </>
        }
        action={
          <Link href="/lab" className="text-sm font-medium text-teal hover:underline">
            Back to the lab
          </Link>
        }
      />
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {[
          ["Precision", withInterval(data.precision)],
          ["Recall", withInterval(data.recall)],
          ["False-positive rate", withInterval(data.false_positive_rate)],
          ["Invoices flagged for review", `${count(data.manual_review_invoices)} of ${count(data.invoices)}`],
          ["Amount accuracy on true positives", percent(data.amount_accuracy)],
          ["Findings with valid citations", percent(data.grounding_rate)],
          ["Evidence coverage", percent(data.metrics.evidence_coverage)],
          ["Model calls that failed", data.invoices_failed === null ? "no model" : count(data.invoices_failed)],
        ].map(([name, value]) => (
          <Card key={name} className="px-5 py-4">
            <p className="text-xs font-medium uppercase tracking-wide text-ink-faint">{name}</p>
            <p className="tabular mt-1.5 text-lg font-semibold">{value}</p>
          </Card>
        ))}
      </div>

      <div className="grid gap-6 xl:grid-cols-2">
        <Card>
          <CardHeader title="By discrepancy type" />
          <div className="overflow-x-auto">
            <table className="w-full">
              <thead>
                <tr className="border-b border-line-soft">
                  <th className={th}>Type</th>
                  <th className={`${th} text-right`}>Caught</th>
                  <th className={`${th} text-right`}>False alarms</th>
                  <th className={`${th} text-right`}>Missed</th>
                  <th className={`${th} text-right`}>Precision</th>
                  <th className={`${th} text-right`}>Recall</th>
                </tr>
              </thead>
              <tbody>
                {Object.entries(data.metrics.by_category).map(([type, row]) => (
                  <tr key={type} className="border-b border-line-soft last:border-0">
                    <td className={td}>{label(TYPE_LABELS, type)}</td>
                    <td className={`${td} tabular text-right`}>{row.true_positives}</td>
                    <td className={`${td} tabular text-right`}>{row.false_positives}</td>
                    <td className={`${td} tabular text-right`}>{row.false_negatives}</td>
                    <td className={`${td} tabular text-right`}>{percent(row.precision)}</td>
                    <td className={`${td} tabular text-right`}>{percent(row.recall)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
        <Card>
          <CardHeader title="Scenarios with errors" hint="Scenarios the run handled perfectly are left out." />
          {scenarios.length === 0 ? (
            <p className="px-5 py-6 text-sm text-ink-soft">No errors in any scenario.</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full">
                <thead>
                  <tr className="border-b border-line-soft">
                    <th className={th}>Scenario</th>
                    <th className={`${th} text-right`}>Invoices</th>
                    <th className={`${th} text-right`}>Caught</th>
                    <th className={`${th} text-right`}>Wrongly flagged</th>
                  </tr>
                </thead>
                <tbody>
                  {scenarios.map(([scenario, row]) => (
                    <tr key={scenario} className="border-b border-line-soft last:border-0">
                      <td className={td}>{fieldLabel(scenario)}</td>
                      <td className={`${td} tabular text-right`}>{row.invoices}</td>
                      <td className={`${td} tabular text-right`}>
                        {row.has_anomaly ? `${row.caught} of ${row.invoices}` : "valid"}
                      </td>
                      <td className={`${td} tabular text-right`}>{row.wrongly_flagged}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </Card>
      </div>

      <Card>
        <CardHeader
          title={`Failure cases (${data.failures.length})`}
          hint="Every invoice the run got wrong. Open one to see what the pipeline said and the evidence it cited."
        />
        {data.failures.length === 0 ? (
          <Empty title="No failure cases" />
        ) : (
          <ul>
            {data.failures.map((failure) => {
              const isOpen = open === failure.invoice_id;
              const missed = failure.expected !== "none" && !failure.predicted.includes(failure.expected);
              return (
                <li key={failure.invoice_id} className="border-b border-line-soft last:border-0">
                  <button
                    onClick={() => setOpen(isOpen ? null : failure.invoice_id)}
                    aria-expanded={isOpen}
                    className="flex w-full flex-wrap items-center gap-x-3 gap-y-1 px-5 py-3 text-left text-sm hover:bg-canvas"
                  >
                    <span className="font-mono text-xs">{failure.invoice_id}</span>
                    <Badge tone={missed ? "medium" : "high"}>{missed ? "Missed" : "False alarm"}</Badge>
                    {missed && failure.extra_types.length > 0 ? <Badge tone="high">and false alarm</Badge> : null}
                    <span className="text-ink-soft">{fieldLabel(failure.scenario)}</span>
                    <span className="ml-auto text-ink-soft">
                      expected {label(TYPE_LABELS, failure.expected).toLowerCase()}, flagged{" "}
                      {failure.predicted.length
                        ? failure.predicted.map((type) => label(TYPE_LABELS, type).toLowerCase()).join(", ")
                        : "nothing"}
                    </span>
                  </button>
                  {isOpen ? (
                    <div className="bg-canvas px-5 py-4">
                      {failure.findings.length === 0 ? (
                        <p className="text-sm text-ink-soft">The pipeline raised no flag on this invoice.</p>
                      ) : (
                        <ul className="flex flex-col gap-3">
                          {failure.findings.map((finding) => (
                            <li key={finding.finding_id} className="rounded-md border border-line bg-panel px-4 py-3 text-sm">
                              <p className="font-medium">
                                {label(TYPE_LABELS, finding.type)}{" "}
                                <span className="font-normal text-ink-faint">
                                  · found by {finding.detection_method === "llm" ? "the model" : "a rule"}
                                </span>
                              </p>
                              <p className="mt-1 text-ink-soft">{finding.explanation}</p>
                              <p className="mt-2 text-xs text-ink-faint">
                                Cited:{" "}
                                {finding.evidence
                                  .map((item) => `${item.record_id} ${item.field} = ${item.value}`)
                                  .join("; ")}
                              </p>
                            </li>
                          ))}
                        </ul>
                      )}
                    </div>
                  ) : null}
                </li>
              );
            })}
          </ul>
        )}
      </Card>
    </div>
  );
}

function Lab() {
  const { data, error, loading, reload } = useApi<Listing>("/api/experiments", (listing) =>
    (listing?.runs ?? []).some((run) => run.status === "running") ? 2500 : null,
  );

  return (
    <div className="flex flex-col gap-6">
      <PageTitle
        title="Experiment Lab"
        subtitle="Does adding a model improve on rules? Three pipelines, the same labelled data, scored by code. Every figure here comes from a recorded run."
      />
      {data ? <Notice>{data.notice} One small local model was tested; larger models may behave differently.</Notice> : null}
      {error ? <ErrorBox error={error} retry={reload} /> : null}
      {loading && !data ? <Loading what="Loading runs" /> : null}
      {data ? (
        <>
          {data.runs.some((run) => run.status === "completed") ? (
            <Compare runs={data.runs} />
          ) : (
            <Card>
              <Empty title="No recorded runs yet">Launch a run below to produce the first figures.</Empty>
            </Card>
          )}
          <Active runs={data.runs} />
          <Launch datasets={data.datasets} onStarted={reload} />
        </>
      ) : null}
    </div>
  );
}

export default function LabPage() {
  const run = useSearchParams().get("run");
  return run ? <Drilldown key={run} runId={run} /> : <Lab />;
}
