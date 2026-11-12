"use client";

import { useCallback, useEffect, useState, useSyncExternalStore } from "react";
import type { ReactNode } from "react";

import { api } from "@/lib/api";
import { STATUS_LABELS, label } from "@/lib/format";

export function cx(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(" ");
}

export function Card({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <section className={cx("rounded-lg border border-line bg-panel", className)}>{children}</section>
  );
}

export function CardHeader({
  title,
  hint,
  action,
}: {
  title: string;
  hint?: string;
  action?: ReactNode;
}) {
  return (
    <div className="flex items-start justify-between gap-4 border-b border-line-soft px-5 py-3.5">
      <div>
        <h2 className="text-sm font-semibold text-ink">{title}</h2>
        {hint ? <p className="mt-0.5 text-xs text-ink-faint">{hint}</p> : null}
      </div>
      {action}
    </div>
  );
}

export function PageTitle({
  title,
  subtitle,
  action,
}: {
  title: string;
  subtitle?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div>
        <h1 className="text-xl font-semibold tracking-tight text-ink">{title}</h1>
        {subtitle ? <p className="mt-1 max-w-3xl text-sm text-ink-soft">{subtitle}</p> : null}
      </div>
      {action}
    </div>
  );
}

type ButtonProps = React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary" | "ghost";
  busy?: boolean;
};

export function Button({ variant = "secondary", busy, className, children, disabled, ...rest }: ButtonProps) {
  const styles = {
    primary: "bg-teal text-white hover:bg-teal-dark border-teal",
    secondary: "bg-panel text-ink hover:bg-canvas border-line",
    ghost: "bg-transparent text-ink-soft hover:bg-line-soft border-transparent",
  }[variant];
  return (
    <button
      {...rest}
      disabled={disabled || busy}
      className={cx(
        "inline-flex items-center justify-center gap-2 rounded-md border px-3.5 py-2 text-sm font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-55",
        styles,
        className,
      )}
    >
      {busy ? <Spinner small /> : null}
      {children}
    </button>
  );
}

export function LinkButton({
  href,
  children,
  download,
}: {
  href: string;
  children: ReactNode;
  download?: boolean;
}) {
  return (
    <a
      href={href}
      download={download}
      className="inline-flex items-center justify-center rounded-md border border-line bg-panel px-3.5 py-2 text-sm font-medium text-ink transition-colors hover:bg-canvas"
    >
      {children}
    </a>
  );
}

export function Spinner({ small }: { small?: boolean }) {
  const size = small ? "h-3.5 w-3.5" : "h-5 w-5";
  return (
    <span
      role="status"
      aria-label="Loading"
      className={cx("inline-block rounded-full border-2 border-current border-t-transparent", size)}
      style={{ animation: "spin 0.8s linear infinite" }}
    />
  );
}

export function Loading({ what = "Loading" }: { what?: string }) {
  return (
    <div className="flex items-center gap-3 px-5 py-10 text-sm text-ink-soft">
      <Spinner />
      {what}…
    </div>
  );
}

export function ErrorBox({ error, retry }: { error: string; retry?: () => void }) {
  return (
    <div role="alert" className="rounded-lg border border-high/30 bg-high-tint px-4 py-3 text-sm text-high">
      <p className="font-medium">Something went wrong</p>
      <p className="mt-1 break-words">{error}</p>
      {retry ? (
        <button onClick={retry} className="mt-2 font-medium underline underline-offset-2">
          Try again
        </button>
      ) : null}
    </div>
  );
}

export function Notice({ children }: { children: ReactNode }) {
  return (
    <p className="rounded-md border border-line bg-line-soft px-3.5 py-2 text-xs leading-relaxed text-ink-soft">
      {children}
    </p>
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="px-5 py-12 text-center">
      <p className="text-sm font-medium text-ink">{title}</p>
      {children ? <div className="mx-auto mt-2 max-w-md text-sm text-ink-soft">{children}</div> : null}
    </div>
  );
}

const TONES: Record<string, string> = {
  high: "bg-high-tint text-high",
  medium: "bg-medium-tint text-medium",
  low: "bg-low-tint text-low",
  good: "bg-good-tint text-good",
  teal: "bg-teal-tint text-teal-dark",
  plain: "bg-line-soft text-ink-soft",
};

export function Badge({ tone = "plain", children }: { tone?: string; children: ReactNode }) {
  return (
    <span
      className={cx(
        "inline-flex items-center whitespace-nowrap rounded px-2 py-0.5 text-xs font-medium",
        TONES[tone] ?? TONES.plain,
      )}
    >
      {children}
    </span>
  );
}

export function SeverityBadge({ severity }: { severity: string | null }) {
  if (!severity) return null;
  const text = { high: "High priority", medium: "Medium priority", low: "Low priority" }[severity] ?? severity;
  return <Badge tone={severity}>{text}</Badge>;
}

export function StatusBadge({ status }: { status: string }) {
  const tone = { confirmed: "high", dismissed: "plain", needs_investigation: "medium", open: "teal" }[status];
  return <Badge tone={tone}>{label(STATUS_LABELS, status)}</Badge>;
}

export function Stat({
  name,
  value,
  note,
}: {
  name: string;
  value: ReactNode;
  note?: ReactNode;
}) {
  return (
    <Card className="px-5 py-4">
      <p className="text-xs font-medium uppercase tracking-wide text-ink-faint">{name}</p>
      <p className="tabular mt-1.5 text-2xl font-semibold text-ink">{value}</p>
      {note ? <p className="mt-1 text-xs text-ink-soft">{note}</p> : null}
    </Card>
  );
}

export function Progress({ done, total }: { done: number; total: number }) {
  const share = total > 0 ? Math.min(100, Math.round((done / total) * 100)) : 0;
  return (
    <div className="flex items-center gap-2 text-xs text-ink-soft">
      <div className="h-1.5 w-28 overflow-hidden rounded-full bg-line">
        <div className="h-full bg-teal" style={{ width: `${share}%` }} />
      </div>
      <span className="tabular">{total > 0 ? `${done} of ${total}` : "starting"}</span>
    </div>
  );
}

export const inputClass =
  "rounded-md border border-line bg-panel px-3 py-2 text-sm text-ink placeholder:text-ink-faint";

export const th = "px-4 py-2.5 text-left text-xs font-medium uppercase tracking-wide text-ink-faint";
export const td = "px-4 py-2.5 text-sm text-ink";

export type Loadable<T> = {
  data: T | null;
  error: string | null;
  loading: boolean;
  reload: () => void;
};

type Refresh<T> = number | null | ((data: T | null) => number | null);

/**
 * Fetch `path` when it changes. Pass null to wait. `refresh` polls: a number of
 * milliseconds, or a function of the latest data that returns one (or null to stop).
 */
export function useApi<T>(path: string | null, refresh?: Refresh<T>): Loadable<T> {
  const [state, setState] = useState<{ path: string | null; data: T | null; error: string | null }>({
    path: null,
    data: null,
    error: null,
  });
  const [tick, setTick] = useState(0);

  useEffect(() => {
    if (path === null) return;
    let cancelled = false;
    api<T>(path)
      .then((data) => {
        if (!cancelled) setState({ path, data, error: null });
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        const message = error instanceof Error ? error.message : String(error);
        // Keep what was already shown if this was a background refresh of the same path.
        setState((previous) => ({
          path,
          data: previous.path === path ? previous.data : null,
          error: message,
        }));
      });
    return () => {
      cancelled = true;
    };
  }, [path, tick]);

  const current = state.path === path;
  const data = current ? state.data : null;
  const interval = typeof refresh === "function" ? refresh(data) : (refresh ?? null);

  useEffect(() => {
    if (!interval || path === null) return;
    const timer = setInterval(() => setTick((value) => value + 1), interval);
    return () => clearInterval(timer);
  }, [interval, path]);

  const reload = useCallback(() => setTick((value) => value + 1), []);
  return {
    data,
    error: current ? state.error : null,
    loading: path !== null && !current,
    reload,
  };
}

const storeListeners = new Set<() => void>();

function subscribeStore(listener: () => void): () => void {
  storeListeners.add(listener);
  return () => storeListeners.delete(listener);
}

/** A value remembered in this browser. Null on the server and when storage is unavailable. */
export function useStored(key: string): [string | null, (value: string) => void] {
  const value = useSyncExternalStore(
    subscribeStore,
    () => {
      try {
        return window.localStorage.getItem(key);
      } catch {
        return null;
      }
    },
    () => null,
  );
  const set = useCallback(
    (next: string) => {
      try {
        window.localStorage.setItem(key, next);
      } catch {
        // Not being able to remember the value is harmless.
      }
      storeListeners.forEach((listener) => listener());
    },
    [key],
  );
  return [value, set];
}

export function errorText(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}
