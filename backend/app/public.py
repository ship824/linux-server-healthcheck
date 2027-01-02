"""Demo mode, for putting the app online: visitors use practice servers only, each with their own copy.

Switched on with DEMO_MODE=true. A practice server's owner is kept in its username column, and the
owner is added to its stored name so that names stay unique. Neither is ever shown.
"""
import logging
import os
import re
import secrets
import threading
import time
from collections import deque
from contextvars import ContextVar

from fastapi import HTTPException, Request
from sqlalchemy import select

from .db import Server, Session

log = logging.getLogger("public")
DEMO = os.getenv("DEMO_MODE", "false").strip().lower() in ("1", "true", "yes", "on")
MAX_VISITORS = int(os.getenv("DEMO_MAX_VISITORS", "20"))  # with practice servers at the same time
IDLE_SECONDS = 30 * 60  # a visitor's practice servers are removed after this long without a visit
ACTIVE_SECONDS = 2 * 60  # only visitors with the page open have their servers checked every minute
ACTIONS_PER_MINUTE = (30, 200)  # per visitor, and for everyone together
COOKIE = "visitor"

visitor: ContextVar[str] = ContextVar("visitor", default="")
_seen: dict[str, float] = {}
_actions: dict[str, deque] = {}
_guard = threading.Lock()
_swept = False  # whether the database has been looked at since the app started


def identify(request: Request) -> tuple[str, bool]:
    """The visitor's id from their cookie, or a new one. Returns (id, is new)."""
    value = request.cookies.get(COOKIE, "")
    if re.fullmatch(r"[0-9a-f]{32}", value):
        _seen[value] = time.monotonic()
        return value, False
    return secrets.token_hex(16), True


def too_busy(who: str) -> bool:
    """Counts an action and says whether this visitor, or everyone together, is doing too much."""
    now = time.monotonic()
    with _guard:
        queues = [(_actions.setdefault(key, deque()), limit) for key, limit in zip((who, "*"), ACTIONS_PER_MINUTE)]
        for queue, _ in queues:
            while queue and queue[0] < now - 60:
                queue.popleft()
        if any(len(queue) >= limit for queue, limit in queues):
            return True
        for queue, _ in queues:
            queue.append(now)
    return False


def display_name(server: Server) -> str:
    return server.name.split("~")[0]


def mine(server: Server) -> bool:
    return not DEMO or (server.kind == "demo" and server.username == visitor.get())


def only_mine(query):
    """Limit a query on servers to the ones this visitor may see."""
    return query.where(Server.kind == "demo", Server.username == visitor.get()) if DEMO else query


def refuse_in_demo() -> None:
    if DEMO:
        raise HTTPException(403, "This is switched off in the online demo. Run the app yourself to use your own servers.")


def make_room() -> None:
    """Refuse a new visitor when the demo is full."""
    with Session() as db:
        owners = set(db.scalars(select(Server.username).where(Server.kind == "demo")))
    if visitor.get() not in owners and len(owners) >= MAX_VISITORS:
        raise HTTPException(503, "The demo is busy. Please try again in a few minutes.")


def resting() -> bool:
    """Demo mode: True when no visitor needs a check or a clean-up.

    The scheduled check then leaves the database alone, so a database that sleeps when unused can
    sleep even if something keeps visiting the app to stop it sleeping.
    """
    if not DEMO or not _swept:
        return False
    now = time.monotonic()
    return not any(now - at < ACTIVE_SECONDS or now - at > IDLE_SECONDS for at in list(_seen.values()))


def to_check(servers: list[Server]) -> list[int]:
    """Which servers the scheduled check should look at. In demo mode this also removes idle visitors."""
    global _swept
    if not DEMO:
        return [s.id for s in servers]
    now, keep, idle = time.monotonic(), [], []
    for s in servers:
        if s.kind != "demo":
            continue
        age = now - _seen.setdefault(s.username, now)
        if age > IDLE_SECONDS:
            idle.append(s.id)
        elif age < ACTIVE_SECONDS:
            keep.append(s.id)
    if idle:
        with Session() as db:
            for s in db.scalars(select(Server).where(Server.id.in_(idle))):
                db.delete(s)
            db.commit()
        log.info("Removed %d practice servers of idle visitors", len(idle))
    for who in [w for w, at in list(_seen.items()) if now - at > IDLE_SECONDS]:
        _seen.pop(who, None)
        _actions.pop(who, None)
    _swept = True
    return keep
