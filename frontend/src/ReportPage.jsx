import { useState } from "react";
import { clock, usePolling } from "./lib.js";

const LIKELY = { high: "Very likely", medium: "Likely", low: "Possible" };
const EVIDENCE = { processes: "Process list", errors: "System log", kernel: "Kernel messages", logins: "Logins", services: "Failed services", disk: "Disk contents", network: "Network connections", cron: "Scheduled jobs" };
const evidenceName = (k) => EVIDENCE[k] ?? `Process ${k.split(":")[1]}`;

function Command({ text }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try { await navigator.clipboard.writeText(text); setCopied(true); setTimeout(() => setCopied(false), 2000); } catch { /* the text stays selectable */ }
  };
  return <div className="command"><code>{text}</code><button type="button" onClick={copy}>{copied ? "Copied" : "Copy"}</button></div>;
}

function asText(r) {
  const x = r.result;
  return [`Troubleshooting report: ${r.server}`, clock(r.created_at), "", x.summary, "", "LIKELY CAUSES", ...(x.causes.length ? [] : ["None found."]),
    ...x.causes.flatMap((c) => [`- ${c.title} (${LIKELY[c.likelihood].toLowerCase()})`, ...c.evidence.map((e) => `    ${e}`)]), "", "WHAT TO DO",
    ...x.actions.flatMap((a, i) => [`${i + 1}. ${a.title}. ${a.why}`, ...(a.command ? [`    ${a.command}`] : [])]), "", "HOW THE AGENT WORKED",
    ...r.steps.map((s) => `- ${s.title}: ${s.found}`), "", `Diagnosis by: ${x.engine}`, x.note,
    ...Object.entries(x.evidence).flatMap(([k, v]) => ["", `== ${evidenceName(k)} ==`, v])].join("\n");
}
function download(r) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([asText(r)], { type: "text/plain" }));
  link.download = `report-${r.server.replace(/[^\w.-]+/g, "-")}-${r.id}.txt`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

export default function ReportPage({ id }) {
  const { data: r, error } = usePolling(`/reports/${id}`, (d) => (d.status === "running" ? 900 : 0));
  if (!r) return error ? <p className="hint">{error} <a href="#/">Back to all servers</a></p> : null;
  const x = r.result, running = r.status === "running";
  const steps = (
    <ol className="steps">
      {r.steps.map((s, i) => <li key={i}><strong>{s.title}</strong><span>{s.found}</span></li>)}
      {running && <li className="now"><strong>{r.steps.length ? "Working on the next step…" : "Connecting to the server…"}</strong></li>}
    </ol>
  );
  return (
    <article className="report">
      <a className="back" href={`#/server/${r.server_id}`}>{r.server}</a>
      <h1>{running ? `Finding out what is happening on ${r.server}` : `Report for ${r.server}`}</h1>
      <p className="hint">{clock(r.created_at)}</p>
      {running && <div aria-live="polite">{steps}</div>}
      {r.status === "failed" && <p className="notice unreachable">The investigation could not finish. {x?.error}</p>}
      {r.status === "done" && (
        <>
          <p className="summary">{x.summary}</p>
          {x.actions.length > 0 && (
            <section>
              <h2>What to do</h2>
              <p className="hint">The agent only looks; it never changes your server. Run the commands yourself, on {r.server}.</p>
              <ol className="actions">
                {x.actions.map((a, i) => (
                  <li key={i}><strong>{a.title}</strong><p>{a.why}</p>
                    {a.careful && <p className="careful">Changes the server. Make sure you want this first.</p>}
                    {a.command && <Command text={a.command} />}</li>
                ))}
              </ol>
            </section>
          )}
          {x.causes.length > 0 && (
            <section>
              <h2>Why it is happening</h2>
              <ul className="causes">{x.causes.map((c, i) => (
                <li key={i}><h3>{c.title}</h3><span className="likely">{LIKELY[c.likelihood]}</span><ul>{c.evidence.map((e, j) => <li key={j}>{e}</li>)}</ul></li>
              ))}</ul>
            </section>
          )}
          <details><summary>How the agent worked it out</summary>{steps}<p className="hint">Diagnosis by: {x.engine}. {x.note}</p></details>
          <details><summary>Everything it looked at</summary>{Object.entries(x.evidence).map(([k, v]) => <div key={k}><h3>{evidenceName(k)}</h3><pre>{v}</pre></div>)}</details>
          <button type="button" onClick={() => download(r)}>Download report</button>
        </>
      )}
    </article>
  );
}
