export const API_URL = (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000").replace(/\/$/, "");

export class ApiError extends Error {
  status: number;
  detail: unknown;
  constructor(status: number, message: string, detail?: unknown) {
    super(message);
    this.status = status;
    this.detail = detail;
  }
}

function describe(detail: unknown, fallback: string): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) => (item && typeof item === "object" && "msg" in item ? String(item.msg) : String(item)))
      .join("; ");
  }
  if (detail && typeof detail === "object" && "message" in detail) return String(detail.message);
  return fallback;
}

export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, init);
  } catch {
    throw new ApiError(0, `Cannot reach the ReconLens API at ${API_URL}. Is the backend running?`);
  }
  if (!response.ok) {
    let detail: unknown;
    try {
      detail = (await response.json()).detail;
    } catch {
      detail = undefined;
    }
    throw new ApiError(response.status, describe(detail, `Request failed (${response.status})`), detail);
  }
  return (await response.json()) as T;
}

export function post<T>(path: string, body?: unknown): Promise<T> {
  return api<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body ?? {}),
  });
}

export function put<T>(path: string, body: unknown): Promise<T> {
  return api<T>(path, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
}

export type ImportIssue = { file: string; row: number | null; message: string };

export type ImportRun = {
  id: number;
  run_id: string;
  source: string;
  checksum: string;
  imported_at: string;
  status: string;
  record_counts: Record<string, number>;
  issue_count: number;
  is_demo: boolean;
  issues?: ImportIssue[];
  ignored_files?: string[];
};

export type Analysis = {
  id: number;
  import_id: number;
  import: ImportRun;
  pipeline: string;
  status: "running" | "completed" | "failed";
  started_at: string;
  finished_at: string | null;
  seconds: number | null;
  progress_done: number;
  progress_total: number;
  error: string | null;
  config: Record<string, number>;
  cost_usd: number;
  model: string | null;
  model_calls: number | null;
  input_tokens: number | null;
  output_tokens: number | null;
  failed_invoice_ids: string[];
  skipped_invoice_ids: string[];
  finding_count: number | null;
};

export type Evidence = { record_type: string; record_id: string; field: string; value: string };

export type Finding = {
  id: number;
  finding_id: string;
  analysis_id: number;
  type: string;
  severity: "high" | "medium" | "low";
  invoice_id: string;
  vendor_id: string;
  vendor_name: string | null;
  related_record_ids: string[];
  amount_minor: number | null;
  currency: string | null;
  amount_display: string | null;
  evidence: Evidence[];
  explanation: string;
  detection_method: string;
  pipeline: string;
  link_method: string | null;
  link_confidence: number | null;
  status: "open" | "confirmed" | "dismissed" | "needs_investigation";
};

export type Exposure = Record<string, { minor: number; display: string }>;

export type Group = { findings: number; invoices: number; exposure: Exposure };

export type Overview = {
  notice: string;
  analysis: Analysis;
  record_counts: Record<string, number>;
  invoices: number;
  flagged_invoices: number;
  findings: number;
  exposure: Exposure;
  confirmed_exposure: Exposure;
  by_status: Record<string, number>;
  by_severity: Record<string, number>;
  by_type: ({ type: string } & Group)[];
  by_vendor: ({ vendor_id: string; vendor_name: string | null } & Group)[];
  by_method: Record<string, number>;
  by_month: {
    month: string;
    invoices: number;
    flagged_invoices: number;
    findings: number;
    exposure: Exposure;
  }[];
  top_findings: Finding[];
};

export type Transaction = {
  invoice_id: string;
  invoice_number: string;
  vendor_id: string;
  vendor_name: string;
  invoice_date: string;
  currency: string;
  total_display: string;
  paid_display: string;
  total_minor: number;
  paid_minor: number;
  po_reference: string;
  linked_po_id: string | null;
  link_method: string | null;
  link_confidence: number | null;
  finding_types: string[];
  finding_count: number;
  top_severity: "high" | "medium" | "low" | null;
};

export type DocTable = {
  title: string;
  record_type: string;
  columns: string[];
  rows: { record_id: string; label: string; cells: Record<string, string> }[];
};

export type Doc = {
  kind: string;
  id: string;
  title: string;
  fields: Evidence[];
  tables: DocTable[];
};

export type Link = {
  target_type: string;
  target_id: string;
  method: string;
  confidence: number;
  certain: boolean;
};

export type Review = {
  id: number;
  decision: string;
  previous_status: string;
  reviewer: string;
  note: string;
  created_at: string;
};

export type FindingDetail = {
  finding: Finding;
  analysis: Analysis;
  link: Link | null;
  documents: Doc[];
  reviews: Review[];
  notice: string;
};

export type TransactionDetail = {
  invoice_id: string;
  link: Link | null;
  documents: Doc[];
  findings: Finding[];
};

export type Metric = { value: number | null; ci95_low: number | null; ci95_high: number | null };

export type ExperimentRun = {
  run_id: string;
  pipeline: string;
  model: string | null;
  llm_seed: number | null;
  status: "running" | "completed" | "failed";
  origin: "published" | "local";
  held_out_split: boolean;
  dataset_path: string;
  dataset_checksum: string;
  generator: { generator_version?: string; seed?: number; invoices?: number } | null;
  sample: { size: number; seed: number } | null;
  started_at: string;
  seconds: number | null;
  cost_usd: number;
  progress_done: number;
  progress_total: number;
  error: string | null;
  invoices: number | null;
  anomalous_invoices: number | null;
  true_positives: number | null;
  false_positives: number | null;
  false_negatives: number | null;
  precision: Metric | null;
  recall: Metric | null;
  f1: Metric | null;
  false_positive_rate: Metric | null;
  manual_review_invoices: number | null;
  amount_accuracy: number | null;
  grounding_rate: number | null;
  model_calls: number | null;
  replies_from_cache: number | null;
  invoices_failed: number | null;
  input_tokens: number | null;
  output_tokens: number | null;
  escalated_invoices: number | null;
};

export type Failure = {
  invoice_id: string;
  scenario: string;
  expected: string;
  predicted: string[];
  outcome: string;
  extra_types: string[];
  findings: Omit<Finding, "id" | "analysis_id" | "vendor_name" | "amount_display">[];
};

export type ExperimentDetail = ExperimentRun & {
  metrics: {
    by_category: Record<string, { true_positives: number; false_positives: number; false_negatives: number; precision: number | null; recall: number | null }>;
    by_scenario: Record<string, { invoices: number; has_anomaly: boolean; caught: number | null; wrongly_flagged: number }>;
    exposure: Record<string, { labelled_minor: number; identified_minor: number; rate: number | null }>;
    evidence_coverage: number | null;
  };
  failures: Failure[];
};

export type LabDataset = { key: string; name: string; path: string; invoices: number };

export type Settings = {
  detection: Record<string, number>;
  detection_defaults: Record<string, number>;
  llm: {
    model: string;
    base_url: string;
    max_calls: number | null;
    max_retries: number;
    timeout_seconds: number;
  };
  llm_fixed: { provider: string; temperature: number };
};

export type LlmStatus = {
  provider: string;
  model: string;
  base_url: string;
  reachable: boolean;
  model_available: boolean;
  detail?: string;
};
