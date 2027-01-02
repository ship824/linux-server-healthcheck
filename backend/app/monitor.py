"""Checks every server at once, on a timer or on request, and keeps the list of open problems up to date."""
import logging
import os
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from sqlalchemy import delete, select

from . import anomaly, collector, demo, public
from .db import Anomaly, KnownProcess, Sample, Server, Session, get_settings, now

log = logging.getLogger("monitor")
INTERVAL = max(15, int(os.getenv("CHECK_EVERY_SECONDS", "60")))
KEEP_DAYS = 14
QUICK_KINDS = {"cpu", "network", "process"}  # can jump for a moment, so they are confirmed with a second look

_pool = ThreadPoolExecutor(20, thread_name_prefix="check")
_locks: dict[int, threading.Lock] = {}
_baselines: dict[int, tuple[float, anomaly.Baseline]] = {}
_guard = threading.Lock()


def lock(server_id: int) -> threading.Lock:
    with _guard:
        return _locks.setdefault(server_id, threading.Lock())


def forget(server_id: int) -> None:
    _baselines.pop(server_id, None)


def baseline(db, server_id: int) -> anomaly.Baseline:
    """Learn from the last two days. Unusual readings are left out for 12 hours; after that, a change that stayed is the new normal."""
    cached = _baselines.get(server_id)
    if cached and time.monotonic() - cached[0] < (600 if cached[1].ready else 0):
        return cached[1]
    rows = db.scalars(select(Sample).where(
        Sample.server_id == server_id, Sample.at > now() - timedelta(days=2),
        Sample.unusual.is_(False) | (Sample.at < now() - timedelta(hours=12)))).all()
    learned = anomaly.Baseline(rows)
    _baselines[server_id] = (time.monotonic(), learned)
    return learned


def _new_names(db, server_id: int, names: list[str], ready: bool) -> set[str]:
    known = {k.name: k.first_seen for k in db.scalars(select(KnownProcess).where(KnownProcess.server_id == server_id))}
    for name in {n[:64] for n in names} - known.keys():
        known[name] = now() if ready else None
        db.add(KnownProcess(server_id=server_id, name=name, first_seen=known[name]))
    return {n for n, seen in known.items() if seen and seen > now() - timedelta(hours=12)}


def _sample(server_id: int, d: dict) -> Sample:
    return Sample(server_id=server_id, at=now(), cpu=d["cpu"], mem=d["mem"], disk=d["disk"], rx=d["rx"], tx=d["tx"],
                  load=d["load"][0] / d["cores"], procs=d["procs"], disks={x["mount"]: x["percent"] for x in d["disks"]})


def check(server_id: int, investigate: bool = True) -> bool:
    """One full health check of one server. Returns False if the server could not be reached."""
    with lock(server_id):
        with Session() as db:
            server = db.get(Server, server_id)
            if not server:
                return False
            open_now = {a.kind: a for a in db.scalars(select(Anomaly).where(Anomaly.server_id == server_id, Anomaly.resolved_at.is_(None)))}
            recent = db.scalars(select(Sample).where(Sample.server_id == server_id, Sample.at > now() - timedelta(hours=3)).order_by(Sample.at)).all()
            base = baseline(db, server_id)
            try:
                data = collector.collect(server)
                fresh = _new_names(db, server_id, data["names"], base.ready)
                sample = _sample(server_id, data)
                found = anomaly.detect(data, sample, base, recent, fresh)
                if server.kind != "demo" and any(f.kind in QUICK_KINDS and f.kind not in open_now for f in found):
                    time.sleep(3)
                    data = collector.collect(server)
                    sample = _sample(server_id, data)
                    found = anomaly.detect(data, sample, base, recent, fresh)
            except collector.CollectError as e:
                server.error, server.checked_at = str(e), now()
                db.commit()
                return False
            except Exception:
                log.exception("Check of %s failed", server.name)
                server.error, server.checked_at = "The check failed unexpectedly. The app's log has the details.", now()
                db.commit()
                return False

            sample.unusual = bool(found)
            db.add(sample)
            server.latest, server.error, server.checked_at = data, None, sample.at
            started = []
            for f in found:
                values = dict(severity=f.severity, title=f.title, detail=f.detail, value=f.value, usual=f.usual, method=f.method)
                current = open_now.pop(f.kind, None)
                if current:
                    for k, v in values.items():
                        setattr(current, k, v)
                    current.normal_checks = 0
                else:
                    current = Anomaly(server_id=server_id, kind=f.kind, **values)
                    db.add(current)
                    started.append(current)
            for quiet in open_now.values():  # closed after two normal checks in a row
                quiet.normal_checks += 1
                if quiet.normal_checks >= 2:
                    quiet.resolved_at = now()
            db.commit()
            started_ids = [a.id for a in started]
    if investigate and started_ids and get_settings()["auto_investigate"] == "yes":
        from . import agent
        agent.start(server_id, started_ids[0])
    return True


def check_all(ids: list[int] | None = None) -> int:
    """Check the given servers, or every server that is due."""
    if ids is None:
        with Session() as db:
            ids = public.to_check(db.scalars(select(Server)).all())
    list(_pool.map(check, ids))
    return len(ids)


def _loop() -> None:
    last_clean = 0.0
    while True:
        begun = time.monotonic()
        if public.resting():
            time.sleep(INTERVAL)
            continue
        try:
            check_all()
            if begun - last_clean > 3600:
                last_clean = begun
                with Session() as db:
                    db.execute(delete(Sample).where(Sample.at < now() - timedelta(days=KEEP_DAYS)))
                    db.commit()
        except Exception:
            log.exception("Scheduled check failed")
        time.sleep(max(1, INTERVAL - (time.monotonic() - begun)))


def start() -> None:
    threading.Thread(target=_loop, daemon=True, name="scheduler").start()


def reset_demo(db, server: Server) -> None:
    """Give a practice server three fresh hours of ordinary history, so that learned detection works however old it is."""
    db.execute(delete(Sample).where(Sample.server_id == server.id))
    db.execute(delete(KnownProcess).where(KnownProcess.server_id == server.id))
    rnd = random.Random(public.display_name(server))
    db.add_all(Sample(server_id=server.id, at=now() - timedelta(minutes=180 - i), **demo.history_row(public.display_name(server), rnd)) for i in range(180))
    db.add_all(KnownProcess(server_id=server.id, name=n) for n in demo.names(public.display_name(server)))
    for a in db.scalars(select(Anomaly).where(Anomaly.server_id == server.id, Anomaly.resolved_at.is_(None))):
        a.resolved_at = now()
    forget(server.id)


_adding = threading.Lock()


def add_demo(owner: str = "") -> None:
    """Practice servers arrive with three hours of ordinary history, so detection works straight away."""
    with _adding, Session() as db:  # two open tabs must not add the same servers twice
        taken = set(db.scalars(select(Server.name)))
        ids = []
        for name in demo.PROFILES:
            stored = f"{name}~{owner}" if owner else name
            if stored in taken:
                continue
            server = Server(name=stored, kind="demo", host="simulated", username=owner)
            db.add(server)
            db.flush()
            reset_demo(db, server)
            ids.append(server.id)
        db.commit()
    list(_pool.map(check, ids))
