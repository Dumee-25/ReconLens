import type { Exposure } from "./api";

export const TYPE_LABELS: Record<string, string> = {
  duplicate_invoice: "Duplicate invoice",
  near_duplicate: "Near duplicate",
  price_mismatch: "Price mismatch",
  quantity_mismatch: "Quantity mismatch",
  payment_mismatch: "Payment mismatch",
  missing_po: "Missing PO",
  total_inconsistency: "Total inconsistency",
  supplier_inconsistency: "Supplier inconsistency",
  none: "No anomaly",
};

export const STATUS_LABELS: Record<string, string> = {
  open: "Open",
  confirmed: "Confirmed",
  dismissed: "Dismissed",
  needs_investigation: "Needs investigation",
};

export const PIPELINE_LABELS: Record<string, string> = {
  rules: "Rules",
  hybrid: "Hybrid",
  llm: "LLM-only",
};

export const METHOD_LABELS: Record<string, string> = {
  rule: "Rule",
  llm: "Model, checked by code",
  hybrid: "Hybrid",
};

export const LINK_LABELS: Record<string, string> = {
  exact_id: "Exact PO reference",
  normalized_id: "PO reference, normalised",
  fuzzy_lines: "Inferred from line items",
};

export function label(map: Record<string, string>, key: string | null | undefined): string {
  if (!key) return "";
  return map[key] ?? key.replace(/_/g, " ");
}

export function exposureText(exposure: Exposure | undefined): string {
  const parts = Object.values(exposure ?? {}).map((entry) => entry.display);
  return parts.length ? parts.join(" + ") : "none";
}

export function percent(value: number | null | undefined, digits = 1): string {
  return value === null || value === undefined ? "n/a" : `${(value * 100).toFixed(digits)}%`;
}

export function count(value: number | null | undefined): string {
  return value === null || value === undefined ? "n/a" : value.toLocaleString("en-US");
}

export function duration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined) return "n/a";
  if (seconds < 1) return `${Math.round(seconds * 1000)} ms`;
  if (seconds < 90) return `${seconds.toFixed(1)} s`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} min`;
  return `${(seconds / 3600).toFixed(1)} h`;
}

export function dateTime(iso: string | null | undefined): string {
  if (!iso) return "";
  return new Date(iso).toLocaleString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function fieldLabel(field: string): string {
  const text = field.replace(/_/g, " ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}
