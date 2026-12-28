import { useState } from "react";
import { ago, api, clock, duration, gigabytes, percent, traffic, usePolling } from "./lib.js";
import { ActionButton, Chart, Status } from "./ui.jsx";
import { Investigate } from "./Home.jsx";
import { go } from "./App.jsx";

const RANGES = [[3, "3 hours"], [24, "24 hours"], [168, "7 days"]];

export default function ServerPage({ id, onEdit, onChange }) {
  const [hours, setHours] = useState(3);
  const [removing, setRemoving] = useState(false);
  const { data: fresh, error, reload } = usePolling(`/servers/${id}?hours=${hours}`, () => 5000);
  const [kept, setKept] = useState(null);
  if (fresh && fresh !== kept) setKept(fresh); // keep the old charts on screen while a new range loads
  const s = fresh ?? kept;
  if (!s) return error ? <p className="hint">{error} <a href="#/">Back to all servers</a></p> : null;
  const d = s.latest;

  return (
    <>
      <a className="back" href="#/">All servers</a>
      <section className="top">
        <div>
          <h1>{s.name}</h1>
          <p><Status value={s.status} /> {s.checked_at && `Checked ${ago(s.checked_at)}`}</p>
        </div>
        <div className="line">
          <ActionButton busy="Checking…" run={async () => { await api(`/servers/${id}/check`, "POST"); await reload(); }}>Check now</ActionButton>
          {!s.error && !s.problems.length && d && <Investigate server={s} />}
          {s.kind !== "demo" && <button type="button" className="quiet" onClick={() => onEdit(s)}>Edit</button>}
          {removing
            ? <><ActionButton className="danger" busy="Removing…" run={async () => { await api(`/servers/${id}`, "DELETE"); onChange(); go("/"); }}>Remove with its history</ActionButton>
                <button type="button" className="quiet" onClick={() => setRemoving(false)}>Keep it</button></>
            : <button type="button" className="quiet" onClick={() => setRemoving(true)}>Remove</button>}
        </div>
      </section>

      {s.error && <p className="notice unreachable">{s.error}{d && " The readings below are from the last successful check."}</p>}
      {!s.error && s.problems.length > 0 && (
        <div className={`problem box ${s.status}`}>
          <ul>{s.problems.map((p) => <li key={p.id}><strong>{p.title}.</strong> {p.detail} Noticed {ago(p.started_at)}{p.method === "learned" ? ", because it differs from this server's normal behaviour." : ", because it passed a safety limit."}</li>)}</ul>
          <Investigate server={s} problem={s.problems[0]} primary />
        </div>
      )}

      {s.history.length > 1 && (
        <section>
          <div className="heading"><h2>History</h2>
            <div className="ranges" role="group" aria-label="Time range">{RANGES.map(([h, text]) => <button key={h} type="button" aria-pressed={hours === h} onClick={() => setHours(h)}>{text}</button>)}</div>
          </div>
          <div className="charts">
            <Chart title="CPU" points={s.history} field="cpu" format={percent} max={100} />
            <Chart title="Memory" points={s.history} field="mem" format={percent} max={100} />
            <Chart title="Fullest disk" points={s.history} field="disk" format={percent} max={100} />
            <Chart title="Network traffic" points={s.history} field="net" format={traffic} />
          </div>
        </section>
      )}

      {d && (
        <section>
          <h2>Latest health check</h2>
          <dl className="facts">
            <div><dt>System</dt><dd>{d.os}</dd></div>
            <div><dt>Running for</dt><dd>{duration(d.uptime)}</dd></div>
            <div><dt>Load (1, 5, 15 min)</dt><dd>{d.load.join(", ")} on {d.cores} {d.cores === 1 ? "core" : "cores"}</dd></div>
            <div><dt>Memory</dt><dd>{gigabytes(d.mem_total_kb - d.mem_free_kb)} of {gigabytes(d.mem_total_kb)} in use</dd></div>
            <div><dt>Processes</dt><dd>{d.procs}</dd></div>
            <div><dt>Internet</dt><dd>{{ online: "Connected", offline: "No reply to ping" }[d.internet] ?? "Not tested, ping is not installed"}</dd></div>
            {d.failed_services.length > 0 && <div><dt>Failed services</dt><dd>{d.failed_services.join(", ")}</dd></div>}
          </dl>
          <div className="tables">
            <table>
              <caption>Busiest and largest processes</caption>
              <thead><tr><th>Name</th><th>User</th><th className="n">CPU (one core)</th><th className="n">Memory</th></tr></thead>
              <tbody>{d.processes.slice(0, 8).map((p) => <tr key={p.pid} title={p.command}><td>{p.name}</td><td>{p.user}</td><td className="n">{percent(p.cpu)}</td><td className="n">{p.mem.toFixed(1)}%</td></tr>)}</tbody>
            </table>
            <table>
              <caption>Disks</caption>
              <thead><tr><th>Disk</th><th className="n">Used</th><th className="n">Free</th></tr></thead>
              <tbody>{d.disks.map((x) => <tr key={x.mount}><td>{x.mount}</td><td className="n">{percent(x.percent)}</td><td className="n">{gigabytes(x.free_kb)}</td></tr>)}</tbody>
            </table>
          </div>
        </section>
      )}

      {(s.reports.length > 0 || s.past.length > 0) && (
        <section className="tables">
          {s.reports.length > 0 && <div><h2>Reports</h2><ul className="log">{s.reports.map((r) => <li key={r.id}><a href={`#/report/${r.id}`}>{r.summary ?? "Investigation running"}</a><span>{clock(r.created_at)}</span></li>)}</ul></div>}
          {s.past.length > 0 && <div><h2>Earlier problems</h2><ul className="log">{s.past.map((p) => <li key={p.id}>{p.title}<span>{clock(p.started_at)} to {clock(p.resolved_at)}</span></li>)}</ul></div>}
        </section>
      )}
    </>
  );
}
