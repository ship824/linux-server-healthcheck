import { useEffect, useState } from "react";
import { api } from "./lib.js";

const EMPTY = { name: "", host: "", port: 22, username: "", auth: "password", password: "", key: "", passphrase: "" };

export function ServerForm({ server, onSaved, onDone }) {
  const [f, setF] = useState(server ? { ...EMPTY, name: server.name, host: server.host, port: server.port, username: server.username, auth: server.auth } : EMPTY);
  const [state, setState] = useState({});
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  const keep = server ? "Leave empty to keep the saved one" : "";

  const save = async (e) => {
    e.preventDefault();
    const another = e.nativeEvent.submitter?.value === "another";
    setState({ busy: true });
    try {
      await api(server ? `/servers/${server.id}` : "/servers", server ? "PUT" : "POST", { ...f, port: +f.port });
      onSaved();
      if (!another) return onDone();
      setState({ saved: `${f.name || f.host} was added.` });
      setF({ ...f, name: "", host: "" }); // the login is often the same on the next server
    } catch (err) { setState({ error: err.message }); }
  };

  return (
    <form onSubmit={save}>
      {state.saved && <p className="saved" role="status">{state.saved} Now enter the next one.</p>}
      <div className="pair">
        <label>Address<input required autoFocus value={f.host} onChange={set("host")} placeholder="192.168.1.20 or web.example.com" autoCapitalize="off" spellCheck="false" /></label>
        <label className="small">SSH port<input required type="number" min="1" max="65535" value={f.port} onChange={set("port")} /></label>
      </div>
      <label>Name to show<input value={f.name} onChange={set("name")} placeholder="Optional, for example Web server" /></label>
      <label>Username<input required value={f.username} onChange={set("username")} autoCapitalize="off" spellCheck="false" autoComplete="off" /></label>
      <fieldset>
        <legend>Log in with</legend>
        <label className="choice"><input type="radio" name="auth" checked={f.auth === "password"} onChange={() => setF({ ...f, auth: "password" })} />Password</label>
        <label className="choice"><input type="radio" name="auth" checked={f.auth === "key"} onChange={() => setF({ ...f, auth: "key" })} />Private key</label>
      </fieldset>
      {f.auth === "password" ? (
        <label>Password<input type="password" required={!server} value={f.password} onChange={set("password")} placeholder={keep} autoComplete="new-password" /></label>
      ) : (
        <>
          <label>Private key<textarea required={!server} rows="4" value={f.key} onChange={set("key")} placeholder={keep || "Paste the whole key file, for example ~/.ssh/id_ed25519"} spellCheck="false" /></label>
          <label>Key passphrase<input type="password" value={f.passphrase} onChange={set("passphrase")} placeholder="Only if the key has one" autoComplete="new-password" /></label>
        </>
      )}
      <p className="hint">An ordinary user is enough. Logins are stored encrypted on this computer.</p>
      <details>
        <summary>Check this computer (WSL)</summary>
        <p>In your WSL window, run this once:</p>
        <pre>sudo apt install -y openssh-server{"\n"}sudo service ssh start</pre>
        <p>Then use the address <code>host.docker.internal</code> with your WSL username and password. If it does not answer, use the first address shown by <code>hostname -I</code>.</p>
      </details>
      {state.error && <p className="field-error" role="alert">{state.error}</p>}
      <div className="line">
        <button className="primary" disabled={state.busy}>{state.busy ? "Testing the connection…" : server ? "Save changes" : "Add server"}</button>
        {!server && <button value="another" disabled={state.busy}>Add, then add another</button>}
      </div>
    </form>
  );
}

export function SettingsForm({ onDone }) {
  const [f, setF] = useState(null);
  const [state, setState] = useState({});
  useEffect(() => { api("/settings").then((s) => setF({ ...s, api_key: "" }), (e) => setState({ error: e.message })); }, []);
  if (!f) return <p>{state.error ?? "Loading…"}</p>;
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  const choose = (provider, model) => () => setF({ ...f, provider, model, base_url: "", api_key: "", has_key: false });
  const save = async (e) => {
    e.preventDefault();
    setState({ busy: true });
    try {
      const { has_key, ...body } = f;
      await api("/settings", "PUT", body);
      onDone();
    } catch (err) { setState({ error: err.message }); }
  };
  return (
    <form onSubmit={save}>
      <fieldset className="stack">
        <legend>Who works out the causes?</legend>
        <label className="choice"><input type="radio" name="provider" checked={f.provider === "rules"} onChange={choose("rules", "")} /><span>Built-in rules<small>Free and private. Knows the common problems.</small></span></label>
        <label className="choice"><input type="radio" name="provider" checked={f.provider === "claude"} onChange={choose("claude", "claude-sonnet-5-6")} /><span>Claude<small>An AI model that can reason about less common problems. Needs an Anthropic API key, which is billed by use.</small></span></label>
        <label className="choice"><input type="radio" name="provider" checked={f.provider === "openai"} onChange={choose("openai", "")} /><span>Another AI model<small>OpenAI, or a free one on your own computer with Ollama.</small></span></label>
      </fieldset>
      {f.provider !== "rules" && (
        <>
          <label>Model name<input required value={f.model} onChange={set("model")} spellCheck="false" /></label>
          {f.provider === "openai" && <label>Service address<input value={f.base_url} onChange={set("base_url")} placeholder="Empty for OpenAI. Ollama: http://host.docker.internal:11434/v1" spellCheck="false" /></label>}
          <label>API key<input type="password" value={f.api_key} onChange={set("api_key")} placeholder={f.has_key ? "Saved. Leave empty to keep it" : f.provider === "openai" ? "Not needed for Ollama" : ""} autoComplete="new-password" /></label>
          <p className="hint">Each investigation sends readings, process names and log lines to this service. Passwords and tokens are masked where the agent recognises them.</p>
        </>
      )}
      <label className="choice"><input type="checkbox" checked={f.auto_investigate} onChange={(e) => setF({ ...f, auto_investigate: e.target.checked })} /><span>Investigate new problems automatically<small>The report is then ready when you open the problem.</small></span></label>
      {state.error && <p className="field-error" role="alert">{state.error}</p>}
      <div className="line"><button className="primary" disabled={state.busy}>{state.busy ? (f.provider === "rules" ? "Saving…" : "Testing the model…") : "Save settings"}</button></div>
    </form>
  );
}
