"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { createContext, useCallback, useContext, useMemo } from "react";
import type { ReactNode } from "react";

import type { Analysis } from "@/lib/api";
import { PIPELINE_LABELS, dateTime, label } from "@/lib/format";

import { Button, Empty, ErrorBox, Loading, cx, useApi, useStored } from "./ui";

type Workspace = {
  analyses: Analysis[];
  analysis: Analysis | null;
  loading: boolean;
  error: string | null;
  select: (id: number) => void;
  refresh: () => void;
};

const WorkspaceContext = createContext<Workspace | null>(null);
const STORAGE_KEY = "reconlens.analysis";

export function useWorkspace(): Workspace {
  const value = useContext(WorkspaceContext);
  if (!value) throw new Error("useWorkspace must be used inside the app shell");
  return value;
}

const NAV = [
  { href: "/", name: "Overview" },
  { href: "/transactions", name: "Transactions" },
  { href: "/findings", name: "Findings" },
  { href: "/lab", name: "Experiment Lab" },
  { href: "/reports", name: "Reports" },
  { href: "/data", name: "Data" },
  { href: "/settings", name: "Settings" },
];

function describe(analysis: Analysis): string {
  const source = analysis.import.is_demo ? "Demo dataset" : `Import ${analysis.import.id}`;
  return `${source} · ${label(PIPELINE_LABELS, analysis.pipeline)} · ${dateTime(analysis.started_at)}`;
}

export function Shell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const { data, error, loading, reload } = useApi<Analysis[]>("/api/analyses", (list) =>
    (list ?? []).some((item) => item.status === "running") ? 2500 : null,
  );
  const [stored, store] = useStored(STORAGE_KEY);
  const chosen = stored ? Number(stored) : null;
  const select = useCallback((id: number) => store(String(id)), [store]);

  const usable = useMemo(() => (data ?? []).filter((a) => a.status === "completed"), [data]);
  const analysis = useMemo(
    () => usable.find((a) => a.id === chosen) ?? usable[0] ?? null,
    [usable, chosen],
  );
  const workspace: Workspace = {
    analyses: data ?? [],
    analysis,
    loading,
    error,
    select,
    refresh: reload,
  };

  return (
    <WorkspaceContext.Provider value={workspace}>
      <div className="flex min-h-screen">
        <aside className="hidden w-56 shrink-0 flex-col bg-navy text-white md:flex">
          <div className="px-5 pb-6 pt-5">
            <p className="text-lg font-semibold tracking-tight">ReconLens</p>
            <p className="mt-0.5 text-xs text-white/60">Find what doesn’t add up.</p>
          </div>
          <nav className="flex flex-col gap-0.5 px-2.5">
            {NAV.map((item) => {
              const active = item.href === "/" ? pathname === "/" : pathname.startsWith(item.href);
              return (
                <Link
                  key={item.href}
                  href={item.href}
                  aria-current={active ? "page" : undefined}
                  className={cx(
                    "rounded-md px-3 py-2 text-sm transition-colors",
                    active ? "bg-navy-soft font-medium text-white" : "text-white/70 hover:bg-navy-soft hover:text-white",
                  )}
                >
                  {item.name}
                </Link>
              );
            })}
          </nav>
          <p className="mt-auto px-5 py-5 text-xs leading-relaxed text-white/50">
            Synthetic data. A flag is a mismatch that needs review, not a finding of fraud.
          </p>
        </aside>

        <div className="flex min-w-0 flex-1 flex-col">
          <header className="flex flex-wrap items-center gap-3 border-b border-line bg-panel px-4 py-3 sm:px-8">
            <nav className="flex gap-1 overflow-x-auto md:hidden">
              {NAV.map((item) => (
                <Link key={item.href} href={item.href} className="whitespace-nowrap rounded px-2 py-1 text-sm text-ink-soft">
                  {item.name}
                </Link>
              ))}
            </nav>
            <label className="ml-auto flex min-w-0 items-center gap-2 text-sm text-ink-soft">
              <span className="hidden sm:inline">Analysis</span>
              <select
                aria-label="Analysis"
                className="max-w-[26rem] rounded-md border border-line bg-panel px-2.5 py-1.5 text-sm text-ink"
                value={analysis?.id ?? ""}
                onChange={(event) => select(Number(event.target.value))}
                disabled={usable.length === 0}
              >
                {usable.length === 0 ? <option value="">No analysis yet</option> : null}
                {usable.map((item) => (
                  <option key={item.id} value={item.id}>
                    {describe(item)}
                  </option>
                ))}
              </select>
            </label>
          </header>
          <main className="mx-auto w-full max-w-7xl flex-1 px-4 py-7 sm:px-8">{children}</main>
        </div>
      </div>
    </WorkspaceContext.Provider>
  );
}

/** Wrap a page that needs a completed analysis. Shows what to do when there is none. */
export function NeedsAnalysis({ children }: { children: (analysis: Analysis) => ReactNode }) {
  const { analysis, loading, error, refresh, analyses } = useWorkspace();
  if (analysis) return <>{children(analysis)}</>;
  if (loading) return <Loading what="Loading analyses" />;
  if (error) return <ErrorBox error={error} retry={refresh} />;
  const running = analyses.find((a) => a.status === "running");
  return (
    <div className="rounded-lg border border-line bg-panel">
      <Empty title={running ? "An analysis is still running" : "Nothing has been analysed yet"}>
        <p>
          {running
            ? "This page fills in when it finishes. You can follow its progress on the Data page."
            : "Load the demo dataset or upload your own CSV files, then run an analysis."}
        </p>
        <Link href="/data" className="mt-4 inline-block">
          <Button variant="primary">Go to Data</Button>
        </Link>
      </Empty>
    </div>
  );
}
