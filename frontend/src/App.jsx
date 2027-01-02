import { useEffect, useState } from "react";
import { usePolling } from "./lib.js";
import { Dialog } from "./ui.jsx";
import Home from "./Home.jsx";
import ServerPage from "./ServerPage.jsx";
import ReportPage from "./ReportPage.jsx";
import { ServerForm, SettingsForm } from "./Forms.jsx";

const route = () => location.hash.replace(/^#\/?/, "").split("/");
export const go = (path) => { location.hash = path; };

export default function App() {
  const [[page, id], setRoute] = useState(route);
  const [dialog, setDialog] = useState(null);
  const overview = usePolling("/overview", () => 4000);
  useEffect(() => {
    const change = () => { setRoute(route()); scrollTo(0, 0); };
    addEventListener("hashchange", change);
    return () => removeEventListener("hashchange", change);
  }, []);
  const { data, error, reload } = overview;
  const close = () => setDialog(null);

  return (
    <>
      <header className="bar">
        <a className="brand" href="#/">
          <svg viewBox="0 0 32 32" aria-hidden="true"><path d="M2 17h7l3-9 6 17 3.5-8H30" /></svg>
          Server Health Agent
        </a>
        <nav>
          {data?.grafana_url && <a href={data.grafana_url} target="_blank" rel="noreferrer">Charts in Grafana</a>}
          {data && !data.demo && <button type="button" className="quiet" onClick={() => setDialog({ kind: "settings" })}>Settings</button>}
        </nav>
      </header>
      {error && <p className="banner" role="alert">{error}{data?.servers.length ? " The readings below may be out of date." : ""}</p>}
      <main>
        {page === "server" ? <ServerPage key={id} id={id} onEdit={(server) => setDialog({ kind: "server", server })} onChange={reload} />
          : page === "report" ? <ReportPage key={id} id={id} />
          : data && <Home data={data} reload={reload} onAdd={() => setDialog({ kind: "server" })} />}
      </main>
      {dialog?.kind === "server" && (
        <Dialog title={dialog.server ? `Edit ${dialog.server.name}` : "Add a server"} onClose={close}>
          <ServerForm server={dialog.server} onSaved={reload} onDone={close} />
        </Dialog>
      )}
      {dialog?.kind === "settings" && <Dialog title="Settings" onClose={close}><SettingsForm onDone={close} /></Dialog>}
    </>
  );
}
