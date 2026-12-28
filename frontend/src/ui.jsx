import { useEffect, useLayoutEffect, useRef, useState } from "react";

const STATUS = {
  healthy: ["Healthy", "M4 8.5l3 3 5.5-6.5"],
  warning: ["Needs a look", "M8 4v5M8 11.6v.4"],
  critical: ["Act now", "M5 5l6 6M11 5l-6 6"],
  unreachable: ["Can't reach it", "M4 8h8"],
  waiting: ["First check running", "M5 8h.1M8 8h.1M11 8h.1"],
};

export function Status({ value }) {
  const [label, path] = STATUS[value];
  return (
    <span className={`status ${value}`}>
      <svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="8" /><path d={path} /></svg>
      {label}
    </span>
  );
}

export function Meter({ label, value, alert }) {
  return (
    <div className={alert ? "meter alert" : "meter"}>
      <span className="meter-label">{label}</span>
      <strong>{Math.round(value)}%</strong>
      <span className="track"><span style={{ width: `${Math.min(100, value)}%` }} /></span>
    </div>
  );
}

export function Trace({ values }) {
  if (values.length < 2) return <span className="trace" />;
  const pts = values.map((v, i) => `${((i / (values.length - 1)) * 116 + 2).toFixed(1)},${(30 - (Math.min(100, v) / 100) * 28).toFixed(1)}`);
  return <svg className="trace" viewBox="0 0 120 32" preserveAspectRatio="none" aria-hidden="true"><polyline points={pts.join(" ")} /></svg>;
}

// Runs an action, keeps the button busy meanwhile, and shows what went wrong next to it.
export function ActionButton({ run, busy, className = "", children, disabled }) {
  const [state, setState] = useState({ working: false, error: null });
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);
  const click = async () => {
    setState({ working: true, error: null });
    let error = null;
    try { await run(); } catch (e) { error = e.message; }
    if (mounted.current) setState({ working: false, error });
  };
  return (
    <span className="action">
      <button type="button" className={className} onClick={click} disabled={disabled || state.working} aria-busy={state.working}>
        {state.working ? busy : children}
      </button>
      {state.error && <span className="field-error" role="alert">{state.error}</span>}
    </span>
  );
}

export function Dialog({ title, onClose, children }) {
  const ref = useRef();
  useEffect(() => { ref.current.showModal(); }, []);
  return (
    <dialog ref={ref} onClose={onClose} aria-label={title}>
      <header><h2>{title}</h2><button type="button" className="quiet" onClick={() => ref.current.close()}>Close</button></header>
      {children}
    </dialog>
  );
}

function niceTop(max) {
  const step = 10 ** Math.floor(Math.log10(max));
  return [1, 2, 5, 10].map((m) => m * step).find((v) => v >= max);
}

export function Chart({ title, points, field, format, max }) {
  const box = useRef();
  const [width, setWidth] = useState(400);
  const [hover, setHover] = useState(null);
  useLayoutEffect(() => {
    const watch = new ResizeObserver(([e]) => setWidth(e.contentRect.width));
    watch.observe(box.current);
    return () => watch.disconnect();
  }, []);
  const height = 130, left = 46, right = 8, top = 8, bottom = 22;
  const times = points.map((p) => new Date(p.at).getTime());
  const from = times[0], to = times.at(-1);
  const ceiling = max ?? niceTop(Math.max(1000, ...points.map((p) => p[field])));
  const x = (t) => left + ((t - from) / (to - from || 1)) * (width - left - right);
  const y = (v) => top + (1 - v / ceiling) * (height - top - bottom);
  const line = points.map((p, i) => `${x(times[i]).toFixed(1)},${y(p[field]).toFixed(1)}`);
  const day = to - from > 86400e3;
  const label = (t) => new Date(t).toLocaleString([], day ? { day: "numeric", month: "short" } : { hour: "2-digit", minute: "2-digit" });
  const nearest = (px) => times.reduce((best, t, i) => (Math.abs(x(t) - px) < Math.abs(x(times[best]) - px) ? i : best), 0);
  const step = (e) => {
    const move = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (!move) return;
    e.preventDefault();
    setHover((h) => Math.max(0, Math.min(points.length - 1, (h ?? points.length - 1) + move)));
  };
  const at = hover === null ? null : points[Math.min(hover, points.length - 1)];
  return (
    <figure className="chart">
      <figcaption><span>{title}</span><strong>{format((at ?? points.at(-1))[field])}</strong><span className="when">{at ? new Date(at.at).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "now"}</span></figcaption>
      <div ref={box}>
        <svg width={width} height={height} role="img" tabIndex={0} onKeyDown={step} onBlur={() => setHover(null)}
          aria-label={`${title}: now ${format(points.at(-1)[field])}, highest ${format(Math.max(...points.map((p) => p[field])))}`}
          onPointerMove={(e) => setHover(nearest(e.clientX - e.currentTarget.getBoundingClientRect().left))} onPointerLeave={() => setHover(null)}>
          {[0, ceiling / 2, ceiling].map((v) => (
            <g key={v}><line className="grid" x1={left} x2={width - right} y1={y(v)} y2={y(v)} /><text x={left - 6} y={y(v) + 4} textAnchor="end">{format(v).replace("/s", "")}</text></g>
          ))}
          <text x={left} y={height - 4}>{label(from)}</text>
          <text x={width - right} y={height - 4} textAnchor="end">{label(to)}</text>
          <polygon points={`${x(from)},${y(0)} ${line.join(" ")} ${x(to)},${y(0)}`} />
          <polyline points={line.join(" ")} />
          {at && <g><line className="cross" x1={x(new Date(at.at).getTime())} x2={x(new Date(at.at).getTime())} y1={top} y2={y(0)} /><circle cx={x(new Date(at.at).getTime())} cy={y(at[field])} r="4.5" /></g>}
        </svg>
      </div>
    </figure>
  );
}
