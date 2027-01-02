"""The web API, and the server for the user interface."""
import logging
import os
from contextlib import asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import agent, anomaly, collector, llm, metrics, monitor, public
from .db import Anomaly, Report, Sample, Server, Session, encrypt, get_settings, init_db, now, save_settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("paramiko").setLevel(logging.CRITICAL)  # connection problems are shown in the interface instead
HOSTS = os.getenv("ALLOWED_HOSTS", "localhost,127.0.0.1,app").split(",")
GRAFANA_URL = os.getenv("GRAFANA_URL", "http://localhost:3000")


@asynccontextmanager
async def lifespan(_):
    init_db()
    agent.close_interrupted()
    monitor.start()
    yield


app = FastAPI(title="Server Health Agent", lifespan=lifespan,
              **({"docs_url": None, "redoc_url": None, "openapi_url": None} if public.DEMO else {}))
app.add_middleware(TrustedHostMiddleware, allowed_hosts=HOSTS)


@app.middleware("http")
async def same_site_only(request: Request, call_next):
    """Other websites open in the same browser must not be able to control this app."""
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD") and origin and urlsplit(origin).hostname not in HOSTS:
        return JSONResponse({"detail": "Request from another website refused."}, 403)
    return await call_next(request)


if public.DEMO:
    @app.middleware("http")
    async def visitors(request: Request, call_next):
        """Give each visitor their own id, and stop anyone pressing buttons too fast."""
        who, new = public.identify(request)
        if request.method not in ("GET", "HEAD") and public.too_busy(who):
            return JSONResponse({"detail": "Too many actions at once. Wait a minute and try again."}, 429)
        public.visitor.set(who)
        response = await call_next(request)
        if new:
            secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https"
            response.set_cookie(public.COOKIE, who, max_age=86400, httponly=True, samesite="lax", secure=secure)
        return response


class ServerIn(BaseModel):
    name: str = Field(default="", max_length=80)
    host: str = Field(min_length=1, max_length=255)
    port: int = Field(default=22, ge=1, le=65535)
    username: str = Field(min_length=1, max_length=80)
    auth: Literal["password", "key"] = "password"
    password: str = ""
    key: str = Field(default="", max_length=20000)
    passphrase: str = ""

    @field_validator("name", "host", "username")
    @classmethod
    def tidy(cls, v):
        return v.strip()


class FaultIn(BaseModel):
    kind: Literal["cpu", "memory", "disk", "network", "process"] | None


class SettingsIn(BaseModel):
    provider: Literal["rules", "claude", "openai"]
    model: str = Field(default="", max_length=100)
    api_key: str = Field(default="", max_length=500)
    base_url: str = Field(default="", max_length=300)
    auto_investigate: bool = True


def _find(db, server_id: int) -> Server:
    server = db.get(Server, server_id)
    if not server or not public.mine(server):
        raise HTTPException(404, "This server is no longer in the list.")
    return server


def _status(server: Server, problems: list) -> str:
    if server.error:
        return "unreachable"
    if any(p.severity == "critical" for p in problems):
        return "critical"
    if problems:
        return "warning"
    return "healthy" if server.latest else "waiting"


def _anomaly(a: Anomaly, report: Report | None = None) -> dict:
    return {"id": a.id, "kind": a.kind, "severity": a.severity, "title": a.title, "detail": a.detail, "method": a.method,
            "started_at": a.started_at, "resolved_at": a.resolved_at, "report_id": report.id if report else None, "report_status": report.status if report else None}


def _summary(db, server: Server) -> dict:
    problems = db.scalars(select(Anomaly).where(Anomaly.server_id == server.id, Anomaly.resolved_at.is_(None)).order_by(Anomaly.severity, Anomaly.id)).all()
    learned = db.scalar(select(func.count()).select_from(select(Sample.id).where(Sample.server_id == server.id).limit(anomaly.LEARN_AFTER).subquery()))
    # An investigation covers everything unusual on the server, so the newest one since the problem began applies
    last = db.scalar(select(Report).where(Report.server_id == server.id).order_by(Report.id.desc()).limit(1))
    d = server.latest or {}
    return {
        "id": server.id, "name": public.display_name(server), "kind": server.kind, "host": server.host, "port": server.port, "username": "" if public.DEMO else server.username, "auth": server.auth,
        "fault": (server.fault or {}).get("kind"), "status": _status(server, problems), "error": server.error, "checked_at": server.checked_at,
        "learning": {"have": learned, "need": anomaly.LEARN_AFTER},
        "readings": {k: d[k] for k in ("cpu", "mem", "disk", "rx", "tx")} if d else None,
        "problems": [_anomaly(a, last if last and (last.finished_at or now()) >= a.started_at and last.status != "failed" else None) for a in problems],
        "recent_cpu": list(reversed(db.scalars(select(Sample.cpu).where(Sample.server_id == server.id).order_by(Sample.at.desc()).limit(60)).all())),
    }


@app.get("/api/overview")
def overview():
    with Session() as db:
        servers = [_summary(db, s) for s in db.scalars(public.only_mine(select(Server)).order_by(Server.name))]
    order = {"critical": 0, "warning": 1, "unreachable": 2, "waiting": 3, "healthy": 4}
    servers.sort(key=lambda s: order[s["status"]])
    return {"servers": servers, "grafana_url": None if public.DEMO else GRAFANA_URL, "every_seconds": monitor.INTERVAL, "demo": public.DEMO}


@app.post("/api/check")
def check_everything():
    with Session() as db:
        ids = db.scalars(public.only_mine(select(Server.id))).all()
    return {"checked": monitor.check_all(ids)}


def _save_server(db, server: Server, body: ServerIn) -> None:
    server.name = body.name or body.host
    if db.scalar(select(Server.id).where(Server.name == server.name, Server.id != (server.id or 0))):
        raise HTTPException(409, f"You already have a server called “{server.name}”. Choose another name.")
    server.host, server.port, server.username, server.auth = body.host, body.port, body.username, body.auth
    if body.auth == "password" and body.password:
        server.secret = encrypt({"password": body.password})
    elif body.auth == "key" and body.key:
        server.secret = encrypt({"key": body.key, "passphrase": body.passphrase})
    server.host_key = None
    try:
        collector.collect(server)  # a wrong address or password is reported before anything is saved
    except collector.CollectError as e:
        raise HTTPException(400, str(e))


@app.post("/api/servers", status_code=201)
def add_server(body: ServerIn):
    public.refuse_in_demo()
    if not (body.password if body.auth == "password" else body.key):
        raise HTTPException(400, "Enter the password." if body.auth == "password" else "Paste the private key.")
    with Session() as db, db.no_autoflush:
        server = Server(kind="ssh")
        _save_server(db, server, body)
        db.add(server)
        db.commit()
        server_id = server.id
    monitor.check(server_id)
    return {"id": server_id}


@app.put("/api/servers/{server_id}")
def edit_server(server_id: int, body: ServerIn):
    public.refuse_in_demo()
    with Session() as db, db.no_autoflush:
        server = _find(db, server_id)
        if server.kind == "demo":
            raise HTTPException(400, "Practice servers cannot be edited.")
        moved = (body.host, body.port, body.username) != (server.host, server.port, server.username)
        if (moved or body.auth != server.auth) and not (body.password if body.auth == "password" else body.key):
            raise HTTPException(400, f"Enter the {body.auth} again, because the server or the login has changed.")
        _save_server(db, server, body)
        db.commit()
    monitor.check(server_id)
    return {"id": server_id}


@app.delete("/api/servers/{server_id}", status_code=204)
def remove_server(server_id: int):
    with Session() as db:
        db.delete(_find(db, server_id))
        db.commit()
    monitor.forget(server_id)


@app.get("/api/servers/{server_id}")
def server_detail(server_id: int, hours: int = 3):
    hours = max(1, min(hours, 24 * monitor.KEEP_DAYS))
    with Session() as db:
        server = _find(db, server_id)
        rows = db.execute(select(Sample.at, Sample.cpu, Sample.mem, Sample.disk, Sample.rx, Sample.tx)
                          .where(Sample.server_id == server_id, Sample.at > now() - timedelta(hours=hours)).order_by(Sample.at)).all()
        size = max(1, -(-len(rows) // 240))
        points = []
        for i in range(0, len(rows), size):  # keep the highest reading of each group so that peaks stay visible
            group = rows[i:i + size]
            points.append({"at": group[-1].at, "cpu": max(r.cpu for r in group), "mem": max(r.mem for r in group), "disk": max(r.disk for r in group),
                           "net": round(max(r.rx + r.tx for r in group))})
        past = db.scalars(select(Anomaly).where(Anomaly.server_id == server_id, Anomaly.resolved_at.is_not(None)).order_by(Anomaly.id.desc()).limit(10)).all()
        reports = db.scalars(select(Report).where(Report.server_id == server_id).order_by(Report.id.desc()).limit(10)).all()
        latest = {k: v for k, v in (server.latest or {}).items() if k != "names"}
        return _summary(db, server) | {
            "latest": latest or None, "history": points, "past": [_anomaly(a) for a in past],
            "reports": [{"id": r.id, "status": r.status, "created_at": r.created_at, "summary": (r.result or {}).get("summary") or (r.result or {}).get("error")} for r in reports]}


@app.post("/api/servers/{server_id}/check")
def check_one(server_id: int):
    if public.DEMO:
        with Session() as db:
            _find(db, server_id)
    return {"reached": monitor.check(server_id)}


@app.post("/api/servers/{server_id}/investigate")
def investigate(server_id: int):
    with Session() as db:
        _find(db, server_id)
    return {"report_id": agent.start(server_id)}


@app.get("/api/reports/{report_id}")
def read_report(report_id: int):
    with Session() as db:
        r = db.get(Report, report_id)
        if not r:
            raise HTTPException(404, "This report no longer exists.")
        server = db.get(Server, r.server_id)
        if not public.mine(server):
            raise HTTPException(404, "This report no longer exists.")
        return {"id": r.id, "server_id": r.server_id, "server": public.display_name(server), "status": r.status, "steps": r.steps, "result": r.result,
                "created_at": r.created_at, "finished_at": r.finished_at}


@app.post("/api/demo")
def add_demo():
    if public.DEMO:
        public.make_room()
    monitor.add_demo(public.visitor.get())
    return {"ok": True}


@app.delete("/api/demo", status_code=204)
def remove_demo():
    with Session() as db:
        for s in db.scalars(public.only_mine(select(Server).where(Server.kind == "demo"))):
            db.delete(s)
        db.commit()


@app.post("/api/servers/{server_id}/fault")
def simulate(server_id: int, body: FaultIn):
    with monitor.lock(server_id), Session() as db:  # wait for a running check to finish first
        server = _find(db, server_id)
        if server.kind != "demo":
            raise HTTPException(400, "Problems can only be simulated on practice servers.")
        server.fault = {"kind": body.kind} if body.kind else None
        monitor.reset_demo(db, server)
        db.commit()
    monitor.check(server_id)
    return {"ok": True}


@app.get("/api/settings")
def read_settings():
    s = get_settings()
    return {"provider": s["provider"], "model": s["model"], "base_url": s["base_url"], "has_key": bool(s["api_key"]), "auto_investigate": s["auto_investigate"] == "yes"}


@app.put("/api/settings")
def write_settings(body: SettingsIn):
    public.refuse_in_demo()
    old = get_settings()
    values = {"provider": body.provider, "auto_investigate": "yes" if body.auto_investigate else "no"}
    if body.provider != "rules":
        url = body.base_url.strip() if body.provider == "openai" else ""
        if url and not url.startswith(("http://", "https://")):
            raise HTTPException(400, "The service address must start with http:// or https://.")
        # A saved key only goes back to the service it was entered for
        same = body.provider == old["provider"] and url == old["base_url"]
        key = encrypt({"key": body.api_key.strip()}) if body.api_key.strip() else old["api_key"] if same else ""
        if not body.model.strip():
            raise HTTPException(400, "Enter the name of the model to use.")
        if not key and not url:
            raise HTTPException(400, "Enter your API key.")
        values |= {"model": body.model.strip(), "base_url": url, "api_key": key}
        try:
            llm.test(old | values)
        except Exception as e:
            name = type(e).__name__
            if "Authentication" in name or "PermissionDenied" in name:
                raise HTTPException(400, "The service did not accept this API key.")
            if "NotFound" in name:
                raise HTTPException(400, f"The service does not have a model called “{body.model.strip()}”.")
            raise HTTPException(400, f"The model did not answer: {collector.redact(str(e))[:200]}")
    save_settings(values)
    return read_settings()


@app.get("/metrics", include_in_schema=False)
def prometheus():
    if public.DEMO:
        raise HTTPException(404, "Not found")
    return Response(metrics.text(), media_type="text/plain; version=0.0.4")


@app.get("/healthz", include_in_schema=False)
def healthz():
    return {"ok": True}


STATIC = Path(os.getenv("STATIC_DIR", Path(__file__).resolve().parents[2] / "frontend" / "dist"))
if STATIC.is_dir():
    app.mount("/", StaticFiles(directory=STATIC, html=True))
