"""The troubleshooting agent, built with LangGraph.

    confirm -> metrics -> processes -> logs -> causes -> report
                                                ^   |
                                                +- look closer, when the evidence is not enough yet

It only reads from servers. Corrective actions are recommended to a person, never carried out.
"""
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import TypedDict

import httpx
from langgraph.graph import END, START, StateGraph
from sqlalchemy import select

from . import collector, llm, monitor, public, rules
from .db import DEFAULT_SETTINGS, Anomaly, Report, Sample, Server, Session, get_settings, now

log = logging.getLogger("agent")
PROMETHEUS_URL = os.getenv("PROMETHEUS_URL", "http://localhost:9090")
MAX_CLOSER_LOOKS = 2
LOGS_FOR = {"cpu": ["errors", "kernel", "cron"], "memory": ["errors", "kernel"], "disk": ["errors", "kernel"],
            "network": ["errors", "logins"], "process": ["errors", "logins", "cron"]}
STEPS = {"confirm": "Check what is unusual", "metrics": "Look at recent readings", "processes": "Examine running processes",
         "logs": "Read the system logs", "causes": "Work out the likely causes", "look_closer": "Look closer to be sure",
         "report": "Write the report and recommend actions"}
_pool = ThreadPoolExecutor(4, thread_name_prefix="agent")


class State(TypedDict, total=False):
    server_id: int
    settings: dict
    snapshot: dict
    problems: list
    history: dict
    evidence: dict
    causes: list
    need_more: list
    looks: int
    engine: str
    engine_note: str
    result: dict
    found: str  # one line for the progress list


def _server(state: State) -> Server:
    with Session() as db:
        server = db.get(Server, state["server_id"])
    if not server:
        raise collector.CollectError("This server has been removed.")
    return server


def _look(state: State, probes: list[str]) -> dict:
    return state.get("evidence", {}) | collector.investigate(_server(state), probes)


def confirm(state: State) -> dict:
    if not monitor.check(state["server_id"], investigate=False):
        raise collector.CollectError(_server(state).error or "The server could not be reached.")
    with Session() as db:
        server = db.get(Server, state["server_id"])
        rows = db.scalars(select(Anomaly).where(Anomaly.server_id == server.id, Anomaly.resolved_at.is_(None))).all()
        problems = [{"kind": a.kind, "severity": a.severity, "title": a.title, "detail": a.detail, "since": a.started_at.isoformat()} for a in rows]
        snapshot = server.latest
    return {"snapshot": snapshot, "problems": problems, "evidence": {}, "looks": 0,
            "found": " ".join(f"{p['title']}." for p in problems) or "Nothing unusual right now. Looking anyway."}


def _from_prometheus(name: str) -> dict:
    out, end = {}, now().timestamp()
    label = name.replace("\\", "\\\\").replace('"', '\\"')
    for key in ("cpu", "memory", "disk"):
        r = httpx.get(f"{PROMETHEUS_URL}/api/v1/query_range", timeout=5, params={
            "query": f'max(healthcheck_{key}_percent{{server="{label}"}})', "start": end - 3600, "end": end, "step": 60})
        r.raise_for_status()
        series = r.json()["data"]["result"]
        out[key] = [float(v) for _, v in series[0]["values"]] if series else []
    return out


def metrics(state: State) -> dict:
    source = "Prometheus"
    try:
        series = _from_prometheus(_server(state).name)
    except (httpx.HTTPError, KeyError, ValueError):
        series = {}
    if len(series.get("cpu", [])) < 10:  # Prometheus is unavailable or has only just started
        source = "the saved checks"
        with Session() as db:
            rows = db.scalars(select(Sample).where(Sample.server_id == state["server_id"], Sample.at > now() - timedelta(hours=1)).order_by(Sample.at)).all()
        series = {"cpu": [r.cpu for r in rows], "memory": [r.mem for r in rows], "disk": [r.disk for r in rows]}
    history = {k: {"hour_ago": round(v[0], 1), "lowest": round(min(v), 1), "highest": round(max(v), 1), "now": round(v[-1], 1)} for k, v in series.items() if v}
    words = ", ".join(f"{'CPU' if k == 'cpu' else k} {h['hour_ago']:.0f}% to {h['now']:.0f}%" for k, h in history.items())
    return {"history": history, "found": f"Over the last hour: {words} (from {source})."}


def processes(state: State) -> dict:
    top = max(state["snapshot"]["processes"], key=lambda p: p["cpu"], default=None)
    return {"evidence": _look(state, ["processes"]),
            "found": f"{state['snapshot']['procs']} running. The busiest is {top['name']}, at {top['cpu']:.0f}% of one core." if top else "No process details were available."}


def logs(state: State) -> dict:
    kinds = [p["kind"] for p in state["problems"]] or ["cpu"]
    probes = list(dict.fromkeys(x for k in kinds for x in LOGS_FOR[k]))
    if state["snapshot"]["failed_services"]:
        probes.append("services")
    evidence = _look(state, probes)
    texts = [evidence.get(p, "") for p in probes]
    lines = sum(len(t.splitlines()) for t in texts if t != "Nothing found." and not t.startswith("(The logs"))
    if any(t.startswith("(The logs") for t in texts) and not lines:
        found = "This login is not allowed to read the system logs, so the report relies on the other evidence."
    else:
        found = f"{lines} relevant {'line' if lines == 1 else 'lines'} found." if lines else "No relevant errors found."
    return {"evidence": evidence, "found": found}


def causes(state: State) -> dict:
    further = state["looks"] < MAX_CLOSER_LOOKS
    settings, out = state["settings"], None
    extra = {"engine": "Built-in rules", "engine_note": state.get("engine_note", "")}
    if llm.enabled(settings) and not extra["engine_note"]:
        try:
            out = llm.find_causes(settings, state, further)
            extra["engine"] = settings["model"]
        except Exception as e:
            log.warning("AI model failed: %s", e)
            extra["engine_note"] = f"The AI model did not answer ({type(e).__name__}), so the built-in rules were used."
    if out is None:
        out = rules.diagnose(state)
    more = [p for p in dict.fromkeys(out["need_more"]) if collector.allowed_probe(p) and p not in state["evidence"]][:3] if further else []
    lead = f"{out['causes'][0]['title']}." if out["causes"] else "No cause for concern found."
    return {"causes": out["causes"], "need_more": more, **extra, "found": lead + (" Checking further." if more else "")}


def look_closer(state: State) -> dict:
    names = [f"process {p.split(':')[1]}" if ":" in p else collector.PROBES[p].split(",")[0].lower() for p in state["need_more"]]
    return {"evidence": _look(state, state["need_more"]), "looks": state["looks"] + 1, "found": f"Looked at: {', '.join(names)}."}


def report(state: State) -> dict:
    note, plan = state["engine_note"], None
    if state["engine"] != "Built-in rules":
        try:
            plan = llm.make_plan(state["settings"], state)
        except Exception as e:
            log.warning("AI model failed: %s", e)
            note = f"The AI model stopped answering ({type(e).__name__}), so the actions come from the built-in rules."
    if plan is None:
        plan = rules.diagnose(state)
    s = state["snapshot"]
    result = {"summary": plan["summary"], "causes": state["causes"], "actions": plan["actions"], "problems": state["problems"],
              "engine": state["engine"], "note": note, "history": state["history"], "evidence": state["evidence"],
              "readings": {"cpu": s["cpu"], "memory": s["mem"], "disk": s["disk"], "rx": s["rx"], "tx": s["tx"], "processes": s["procs"]}}
    n = len(plan["actions"])
    return {"result": result, "found": f"{n} {'action' if n == 1 else 'actions'} recommended." if n else "No action needed."}


def build():
    g = StateGraph(State)
    for node in (confirm, metrics, processes, logs, causes, look_closer, report):
        g.add_node(node.__name__ if node is not causes else "find_causes", node)
    g.add_edge(START, "confirm")
    g.add_edge("confirm", "metrics")
    g.add_edge("metrics", "processes")
    g.add_edge("processes", "logs")
    g.add_edge("logs", "find_causes")
    g.add_conditional_edges("find_causes", lambda s: "look_closer" if s["need_more"] else "report", ["look_closer", "report"])
    g.add_edge("look_closer", "find_causes")
    g.add_edge("report", END)
    return g.compile()


graph = build()


def start(server_id: int, anomaly_id: int | None = None) -> int:
    """Begin an investigation in the background, or return the one already running for this server."""
    with Session() as db:
        # The row lock keeps two clicks from starting two investigations
        db.execute(select(Server.id).where(Server.id == server_id).with_for_update())
        running = db.scalar(select(Report.id).where(Report.server_id == server_id, Report.status == "running"))
        if running:
            return running
        if anomaly_id is None:
            anomaly_id = db.scalar(select(Anomaly.id).where(Anomaly.server_id == server_id, Anomaly.resolved_at.is_(None)).order_by(Anomaly.severity, Anomaly.id))
        row = Report(server_id=server_id, anomaly_id=anomaly_id, steps=[])
        db.add(row)
        db.commit()
        report_id = row.id
    _pool.submit(_run, report_id, server_id)
    return report_id


def _save(report_id: int, **values) -> None:
    with Session() as db:
        row = db.get(Report, report_id)
        if row:
            for k, v in values.items():
                setattr(row, k, v)
            db.commit()


def _run(report_id: int, server_id: int) -> None:
    steps, result = [], None
    try:
        # The online demo always uses the built-in rules, so visitors can never run up an AI bill
        settings = DEFAULT_SETTINGS if public.DEMO else get_settings()
        for update in graph.stream({"server_id": server_id, "settings": settings}, stream_mode="updates"):
            for node, out in update.items():
                steps = steps + [{"title": STEPS[node.removeprefix("find_")], "found": out["found"]}]
                result = out.get("result", result)
                _save(report_id, steps=steps)
        _save(report_id, status="done", result=result, finished_at=now())
    except collector.CollectError as e:
        _save(report_id, status="failed", result={"error": str(e)}, finished_at=now())
    except Exception:
        log.exception("Investigation %s failed", report_id)
        _save(report_id, status="failed", result={"error": "The investigation stopped unexpectedly. The app's log has the details."}, finished_at=now())


def close_interrupted() -> None:
    with Session() as db:
        for row in db.scalars(select(Report).where(Report.status == "running")):
            row.status, row.finished_at, row.result = "failed", now(), {"error": "The app was restarted during this investigation. Start it again."}
        db.commit()
