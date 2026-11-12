"use client";

import { useState } from "react";

import {
  Badge,
  Button,
  Card,
  CardHeader,
  ErrorBox,
  Loading,
  PageTitle,
  errorText,
  inputClass,
  useApi,
} from "@/components/ui";
import { put } from "@/lib/api";
import type { LlmStatus, Settings } from "@/lib/api";

const THRESHOLDS: { key: string; name: string; help: string }[] = [
  { key: "price_tolerance_minor", name: "Price tolerance", help: "Unit-price difference to ignore, in minor units (cents)." },
  { key: "payment_tolerance_minor", name: "Payment tolerance", help: "Payment difference to ignore, in minor units." },
  { key: "near_duplicate_window_days", name: "Near-duplicate window", help: "Days between two invoices for them to be compared." },
  { key: "near_duplicate_total_tolerance_pct", name: "Near-duplicate total tolerance", help: "Percent by which totals may differ." },
  { key: "description_match_threshold", name: "Description match", help: "Similarity from 0 to 1 needed to match a line by description." },
  { key: "vendor_similarity_threshold", name: "Vendor name match", help: "Similarity from 0 to 1 for a vendor-name variant." },
  { key: "vendor_alias_similarity_threshold", name: "Vendor alias match", help: "Similarity from 0 to 1 for two vendor records to count as one supplier." },
  { key: "fuzzy_po_min_score", name: "Inferred PO link score", help: "Score from 0 to 1 needed to link a PO from line items alone." },
  { key: "po_verification_price_band_pct", name: "PO verification price band", help: "Percent price difference allowed when code checks a PO the model named." },
  { key: "severity_medium_minor", name: "Medium priority from", help: "Amount at issue, in minor units." },
  { key: "severity_high_minor", name: "High priority from", help: "Amount at issue, in minor units." },
];

function asText(values: Record<string, number>): Record<string, string> {
  return Object.fromEntries(Object.entries(values).map(([key, value]) => [key, String(value)]));
}

export default function SettingsPage() {
  const { data, error, loading, reload } = useApi<Settings>("/api/settings");
  if (loading) return <Loading what="Loading settings" />;
  if (error || !data) return <ErrorBox error={error ?? "No data"} retry={reload} />;
  return <Form data={data} />;
}

function Form({ data }: { data: Settings }) {
  const status = useApi<LlmStatus>("/api/llm/status");
  const [detection, setDetection] = useState(() => asText(data.detection));
  const [llm, setLlm] = useState(() => ({
    model: data.llm.model,
    base_url: data.llm.base_url,
    max_calls: data.llm.max_calls === null ? "" : String(data.llm.max_calls),
    max_retries: String(data.llm.max_retries),
    timeout_seconds: String(data.llm.timeout_seconds),
  }));
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);

  async function save() {
    setBusy(true);
    setSaved(false);
    setFailure(null);
    try {
      const numbers = Object.fromEntries(Object.entries(detection).map(([key, value]) => [key, Number(value)]));
      if (Object.values(numbers).some((value) => Number.isNaN(value))) {
        throw new Error("Every threshold must be a number.");
      }
      await put("/api/settings", {
        detection: numbers,
        llm: {
          model: llm.model.trim(),
          base_url: llm.base_url.trim(),
          max_calls: llm.max_calls.trim() === "" ? null : Number(llm.max_calls),
          max_retries: Number(llm.max_retries),
          timeout_seconds: Number(llm.timeout_seconds),
        },
      });
      setSaved(true);
      status.reload();
    } catch (problem) {
      setFailure(errorText(problem));
    } finally {
      setBusy(false);
    }
  }

  function reset() {
    setDetection(asText(data.detection_defaults));
    setSaved(false);
  }

  return (
    <div className="flex flex-col gap-6">
      <PageTitle
        title="Settings"
        subtitle="These apply to analyses and Lab runs started from now on. Each run records the settings it used, so earlier results are unaffected."
      />

      <Card>
        <CardHeader
          title="Detection thresholds"
          action={
            <Button variant="ghost" onClick={reset}>
              Restore defaults
            </Button>
          }
        />
        <div className="grid gap-x-8 gap-y-4 px-5 py-4 sm:grid-cols-2 xl:grid-cols-3">
          {THRESHOLDS.map((item) => (
            <label key={item.key} className="flex flex-col gap-1 text-sm">
              <span className="font-medium text-ink">{item.name}</span>
              <input
                inputMode="decimal"
                value={detection[item.key] ?? ""}
                onChange={(event) => {
                  setDetection({ ...detection, [item.key]: event.target.value });
                  setSaved(false);
                }}
                className={`${inputClass} tabular w-40`}
              />
              <span className="text-xs text-ink-faint">{item.help}</span>
            </label>
          ))}
        </div>
      </Card>

      <Card>
        <CardHeader
          title="Model"
          hint={`Provider: ${data.llm_fixed.provider}. Temperature is fixed at ${data.llm_fixed.temperature} so runs repeat.`}
          action={
            status.data ? (
              status.data.reachable && status.data.model_available ? (
                <Badge tone="good">Model ready</Badge>
              ) : status.data.reachable ? (
                <Badge tone="medium">Model not installed</Badge>
              ) : (
                <Badge tone="medium">Model server not reachable</Badge>
              )
            ) : null
          }
        />
        <div className="grid gap-x-8 gap-y-4 px-5 py-4 sm:grid-cols-2 xl:grid-cols-3">
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium text-ink">Model name</span>
            <input value={llm.model} onChange={(e) => setLlm({ ...llm, model: e.target.value })} className={inputClass} />
          </label>
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium text-ink">Server address</span>
            <input value={llm.base_url} onChange={(e) => setLlm({ ...llm, base_url: e.target.value })} className={inputClass} />
          </label>
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium text-ink">Call budget per run</span>
            <input
              inputMode="numeric"
              placeholder="No limit"
              value={llm.max_calls}
              onChange={(e) => setLlm({ ...llm, max_calls: e.target.value })}
              className={`${inputClass} tabular w-40`}
            />
            <span className="text-xs text-ink-faint">Invoices past the budget are reported as skipped, not as clean.</span>
          </label>
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium text-ink">Retries per call</span>
            <input
              inputMode="numeric"
              value={llm.max_retries}
              onChange={(e) => setLlm({ ...llm, max_retries: e.target.value })}
              className={`${inputClass} tabular w-40`}
            />
          </label>
          <label className="flex flex-col gap-1 text-sm">
            <span className="font-medium text-ink">Timeout per call (seconds)</span>
            <input
              inputMode="numeric"
              value={llm.timeout_seconds}
              onChange={(e) => setLlm({ ...llm, timeout_seconds: e.target.value })}
              className={`${inputClass} tabular w-40`}
            />
          </label>
        </div>
      </Card>

      {failure ? <ErrorBox error={failure} /> : null}
      <div className="flex items-center gap-3">
        <Button variant="primary" busy={busy} onClick={save}>
          Save settings
        </Button>
        {saved ? (
          <span role="status" className="text-sm text-good">
            Saved.
          </span>
        ) : null}
      </div>
    </div>
  );
}
