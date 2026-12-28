import { useCallback, useEffect, useRef, useState } from "react";

export async function api(path, method = "GET", body) {
  let res;
  try {
    res = await fetch("/api" + path, {
      method,
      headers: body ? { "Content-Type": "application/json" } : undefined,
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new Error("The app is not answering. Check that it is still running.");
  }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => null);
  if (res.ok) return data;
  const detail = data?.detail;
  if (Array.isArray(detail)) throw new Error(`Check the “${detail[0].loc.at(-1)}” field: ${detail[0].msg.toLowerCase()}.`);
  throw new Error(detail || "Something went wrong in the app. Try again in a moment.");
}

// Loads something and keeps it fresh. every(data) gives the wait in ms, or 0 to stop.
export function usePolling(path, every) {
  const [state, setState] = useState({ data: null, error: null });
  const timer = useRef();
  const alive = useRef(0);
  const load = useCallback(async () => {
    const run = ++alive.current;
    clearTimeout(timer.current);
    let wait = 5000;
    try {
      const data = await api(path);
      if (run !== alive.current) return;
      setState({ data, error: null });
      wait = every(data);
    } catch (e) {
      if (run !== alive.current) return;
      setState((s) => ({ ...s, error: e.message }));
    }
    if (wait) timer.current = setTimeout(load, wait);
  }, [path]);
  useEffect(() => {
    setState({ data: null, error: null });
    load();
    return () => {
      alive.current++;
      clearTimeout(timer.current);
    };
  }, [load]);
  return { ...state, reload: load };
}

export const percent = (v) => `${Math.round(v)}%`;
export function traffic(v) {
  for (const unit of ["B/s", "KB/s", "MB/s"]) {
    if (v < 1000) return `${v < 10 && unit !== "B/s" ? v.toFixed(1) : Math.round(v)} ${unit}`;
    v /= 1000;
  }
  return `${v.toFixed(1)} GB/s`;
}
export const gigabytes = (kb) => (kb >= 1024 ** 3 ? `${(kb / 1024 ** 3).toFixed(1)} TB` : `${(kb / 1024 ** 2).toFixed(kb < 1024 ** 2 * 10 ? 1 : 0)} GB`);

export function ago(iso) {
  const s = Math.max(0, (Date.now() - new Date(iso)) / 1000);
  if (s < 10) return "just now";
  if (s < 60) return `${Math.round(s)} seconds ago`;
  const [n, unit] = s < 3600 ? [s / 60, "minute"] : s < 86400 ? [s / 3600, "hour"] : [s / 86400, "day"];
  const r = Math.round(n);
  return `${r} ${unit}${r === 1 ? "" : "s"} ago`;
}
export function duration(s) {
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  const part = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
  return d ? `${part(d, "day")}, ${part(h, "hour")}` : h ? `${part(h, "hour")}, ${part(m, "minute")}` : part(m, "minute");
}
export const clock = (iso) => new Date(iso).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
