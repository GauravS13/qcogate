import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../api";
import type { AuditEvent } from "../api";

export interface AsyncState<T> {
  data: T | null;
  error: string | null;
  loading: boolean;
  reload: () => void;
}

/** Load data once, then on reload(). An optional refresh interval suits pages that should stay current. */
export function useAsync<T>(fn: () => Promise<T>, deps: unknown[] = [], refreshMs?: number): AsyncState<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [tick, setTick] = useState(0);
  const reload = useCallback(() => setTick((t) => t + 1), []);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    fn()
      .then((d) => alive && (setData(d), setError(null)))
      .catch((e: unknown) => alive && setError(e instanceof Error ? e.message : String(e)))
      .finally(() => alive && setLoading(false));
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, tick]);

  useEffect(() => {
    if (!refreshMs) return;
    const t = setInterval(reload, refreshMs);
    return () => clearInterval(t);
  }, [refreshMs, reload]);

  return { data, error, loading, reload };
}

/** Subscribe to the live event stream (SSE, or the mock stream). Keeps the newest `limit` events. */
export function useEvents(investigationId?: string, limit = 200): AuditEvent[] {
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const buf = useRef<AuditEvent[]>([]);
  useEffect(() => {
    buf.current = [];
    setEvents([]);
    const off = api.subscribe((e) => {
      buf.current = [e, ...buf.current].slice(0, limit);
      setEvents(buf.current);
    }, investigationId);
    return off;
  }, [investigationId, limit]);
  return events;
}

export const fmtTime = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "medium" }) : "-";

export const fmtDuration = (a: string, b: string | null) => {
  if (!b) return "running";
  const s = Math.max(0, Math.round((new Date(b).getTime() - new Date(a).getTime()) / 1000));
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`;
};

export const shortHash = (h: string | null | undefined, n = 10) => (h ? `${h.slice(0, n)}...` : "-");
