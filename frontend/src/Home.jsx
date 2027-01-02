import { useEffect, useState } from "react";
import { ago, api, traffic } from "./lib.js";
import { ActionButton, Meter, Status, Trace } from "./ui.jsx";
import { go } from "./App.jsx";

export const FAULTS = { cpu: "High CPU use", memory: "Memory filling up", disk: "Disk filling up fast", network: "Flood of network traffic", process: "Suspicious new program" };

function headline(servers) {
  const total = servers.length;
  const bad = servers.filter((s) => s.status !== "healthy" && s.status !== "waiting").length;
  if (!bad) return total === 1 ? "Your server is healthy" : `All ${total} servers are healthy`;
  return total === 1 ? "Your server needs attention" : `${bad} of ${total} servers ${bad === 1 ? "needs" : "need"} attention`;
}

export function Investigate({ server, problem, primary }) {
  if (problem?.report_status === "running") return <a className="button" href={`#/report/${problem.report_id}`}>Investigating… watch</a>;
  if (problem?.report_id) return <a className="button primary" href={`#/report/${problem.report_id}`}>See cause and fix</a>;
  return (
    <ActionButton className={primary ? "primary" : ""} busy="Starting…" run={async () => {
      const { report_id } = await api(`/servers/${server.id}/investigate`, "POST");
      go(`/report/${report_id}`);
    }}>{problem ? "Find out why" : "Investigate this server"}</ActionButton>
  );
}

function Row({ s }) {
  const has = (kind) => s.problems.some((p) => p.kind === kind);
  return (
    <li className={`row ${s.status}`}>
      <a className="who" href={`#/server/${s.id}`}>
        <strong>{s.name}</strong>
        <span>{s.kind === "demo" ? "Practice server" : s.host}</span>
      </a>
      <Status value={s.status} />
      {s.readings && s.status !== "unreachable" ? (
        <>
          <Meter label="CPU" value={s.readings.cpu} alert={has("cpu")} />
          <Meter label="Memory" value={s.readings.mem} alert={has("memory")} />
          <Meter label="Disk" value={s.readings.disk} alert={has("disk")} />
          <div className={has("network") ? "meter alert" : "meter"}><span className="meter-label">Network</span><strong>{traffic(s.readings.rx + s.readings.tx)}</strong></div>
          <div className="trace-box"><span className="meter-label">Recent CPU</span><Trace values={s.recent_cpu} /></div>
        </>
      ) : <p className="why">{s.error ?? "Results appear here in a few seconds."}</p>}
      {s.problems.length > 0 && s.status !== "unreachable" && (
        <div className="problem">
          <ul>{s.problems.map((p) => <li key={p.id}><strong>{p.title}.</strong> {p.detail}</li>)}</ul>
          <Investigate server={s} problem={s.problems[0]} primary />
        </div>
      )}
    </li>
  );
}

function Practice({ servers, reload, online }) {
  const [id, setId] = useState(servers[0].id);
  const [kind, setKind] = useState("cpu");
  const chosen = servers.find((s) => s.id === id) ?? servers[0];
  const active = servers.filter((s) => s.fault);
  const set = async (server, value) => { await api(`/servers/${server.id}/fault`, "POST", { kind: value }); await reload(); };
  return (
    <section className="practice">
      <h2>Try it on a practice server</h2>
      <p>Cause a pretend problem and watch the agent spot it and explain it. Nothing real is affected.</p>
      <div className="line">
        <label>Problem<select value={kind} onChange={(e) => setKind(e.target.value)}>{Object.entries(FAULTS).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
        <label>Server<select value={chosen.id} onChange={(e) => setId(+e.target.value)}>{servers.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
        <ActionButton busy="Causing it…" run={() => set(chosen, kind)}>Cause this problem</ActionButton>
        {active.length > 0 && <ActionButton busy="Fixing…" run={async () => { for (const s of active) await set(s, null); }}>Fix all pretend problems</ActionButton>}
        {!online && <ActionButton className="quiet" busy="Removing…" run={async () => { await api("/demo", "DELETE"); await reload(); }}>Remove practice servers</ActionButton>}
      </div>
    </section>
  );
}

export default function Home({ data, reload, onAdd }) {
  const { servers, every_seconds: every } = data;
  const demo = servers.filter((s) => s.kind === "demo");
  const addPractice = async () => { await api("/demo", "POST"); await reload(); };
  const online = data.demo; // the public demo: practice servers only
  const [failed, setFailed] = useState(null);
  const empty = !servers.length;
  useEffect(() => {
    if (online && empty) { setFailed(null); addPractice().catch((e) => setFailed(e.message)); }
  }, [online, empty]);

  if (online && empty) return (
    <section className="welcome">
      <h1>Setting up your practice servers…</h1>
      {failed && <p className="banner" role="alert">{failed} Reload the page to try again.</p>}
    </section>
  );

  if (!servers.length) return (
    <section className="welcome">
      <h1>Which servers should I look after?</h1>
      <p>Add your Linux servers and they are checked together every minute. When one behaves unusually, the agent finds out why and tells you what to do.</p>
      <div className="line">
        <button type="button" className="primary" onClick={onAdd}>Add a server</button>
        <ActionButton busy="Setting them up…" run={addPractice}>Try it with practice servers</ActionButton>
      </div>
      <p className="hint">You need the server's address and the login you use for SSH. Nothing is installed on the server.</p>
    </section>
  );

  const latest = servers.map((s) => s.checked_at).filter(Boolean).sort().at(-1);
  const learning = servers.filter((s) => s.learning.have < s.learning.need && !s.error);
  return (
    <>
      <section className="top">
        <div>
          <h1>{headline(servers)}</h1>
          <p>{latest && `Last checked ${ago(latest)}. `}Checks repeat by themselves every {every === 60 ? "minute" : `${every} seconds`}.</p>
        </div>
        <div className="line">
          <ActionButton className="primary" busy={`Checking ${servers.length} ${servers.length === 1 ? "server" : "servers"}…`} run={async () => { await api("/check", "POST"); await reload(); }}>
            {servers.length === 1 ? "Check now" : "Check all servers now"}
          </ActionButton>
          {!online && <button type="button" onClick={onAdd}>Add a server</button>}
        </div>
      </section>
      {online && <p className="hint">This is an online demo with pretend servers, private to you. Run the app yourself to check your own.</p>}
      <ul className="rows">{servers.map((s) => <Row key={s.id} s={s} />)}</ul>
      {learning.length > 0 && (
        <p className="hint">
          Still learning what is normal for {learning.map((s) => `${s.name} (${s.learning.have} of ${s.learning.need} checks)`).join(", ")}. Until then, only clear problems such as a nearly full disk are reported.
        </p>
      )}
      {demo.length > 0 ? <Practice servers={demo} reload={reload} online={online} /> : (
        <section className="practice">
          <h2>Try it on a practice server</h2>
          <p>Add pretend servers to cause problems safely. Your own servers are not affected.</p>
          <div className="line"><ActionButton busy="Setting them up…" run={addPractice}>Add practice servers</ActionButton></div>
        </section>
      )}
    </>
  );
}
