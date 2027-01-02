"""PostgreSQL tables, and encryption for the login details stored in them."""
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

from cryptography.fernet import Fernet
from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, String, Text, create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql+psycopg://health:health@localhost:5432/health")
DATA_DIR = Path(os.getenv("DATA_DIR", "./data"))

# Hosting services give addresses that start with postgres:// or postgresql://
DATABASE_URL = re.sub(r"^postgres(ql)?://", "postgresql+psycopg://", DATABASE_URL)

engine = create_engine(DATABASE_URL, pool_size=20, max_overflow=20, pool_pre_ping=True)
Session = sessionmaker(engine, expire_on_commit=False)


def now() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    type_annotation_map = {datetime: DateTime(timezone=True), dict: JSON, list: JSON}


class Server(Base):
    __tablename__ = "servers"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    kind: Mapped[str] = mapped_column(String(10), default="ssh")  # ssh or demo
    host: Mapped[str] = mapped_column(String(255), default="")
    port: Mapped[int] = mapped_column(default=22)
    username: Mapped[str] = mapped_column(String(80), default="")
    auth: Mapped[str] = mapped_column(String(10), default="password")  # password or key
    secret: Mapped[str | None] = mapped_column(Text)  # encrypted
    host_key: Mapped[str | None] = mapped_column(Text)  # the server's identity, remembered on first contact
    fault: Mapped[dict | None]  # demo servers only: the problem being simulated
    latest: Mapped[dict | None]  # last health check in full
    error: Mapped[str | None] = mapped_column(Text)
    checked_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=now)


class Sample(Base):
    __tablename__ = "samples"
    __table_args__ = (Index("samples_by_time", "server_id", "at"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    server_id: Mapped[int] = mapped_column(ForeignKey("servers.id", ondelete="CASCADE"))
    at: Mapped[datetime] = mapped_column(default=now)
    cpu: Mapped[float]
    mem: Mapped[float]
    disk: Mapped[float]
    rx: Mapped[float]
    tx: Mapped[float]
    load: Mapped[float]  # per CPU core
    procs: Mapped[int]
    disks: Mapped[dict]  # mount -> percent used
    unusual: Mapped[bool] = mapped_column(Boolean, default=False)


class KnownProcess(Base):
    __tablename__ = "known_processes"
    server_id: Mapped[int] = mapped_column(ForeignKey("servers.id", ondelete="CASCADE"), primary_key=True)
    name: Mapped[str] = mapped_column(String(64), primary_key=True)
    first_seen: Mapped[datetime | None]  # empty = was already there while learning


class Anomaly(Base):
    __tablename__ = "anomalies"
    id: Mapped[int] = mapped_column(primary_key=True)
    server_id: Mapped[int] = mapped_column(ForeignKey("servers.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))  # cpu, memory, disk, network, process
    severity: Mapped[str] = mapped_column(String(10))  # warning or critical
    title: Mapped[str] = mapped_column(Text)
    detail: Mapped[str] = mapped_column(Text)
    method: Mapped[str] = mapped_column(String(10))  # learned or limit
    value: Mapped[float] = mapped_column(Float)
    usual: Mapped[float | None] = mapped_column(Float)
    started_at: Mapped[datetime] = mapped_column(default=now)
    normal_checks: Mapped[int] = mapped_column(default=0)
    resolved_at: Mapped[datetime | None]


class Report(Base):
    __tablename__ = "reports"
    id: Mapped[int] = mapped_column(primary_key=True)
    server_id: Mapped[int] = mapped_column(ForeignKey("servers.id", ondelete="CASCADE"), index=True)
    anomaly_id: Mapped[int | None] = mapped_column(ForeignKey("anomalies.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(10), default="running")  # running, done, failed
    steps: Mapped[list] = mapped_column(default=list)
    result: Mapped[dict | None]
    created_at: Mapped[datetime] = mapped_column(default=now)
    finished_at: Mapped[datetime | None]


class Setting(Base):
    __tablename__ = "settings"
    key: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


def init_db() -> None:
    for attempt in range(30):  # the database container may still be starting
        try:
            Base.metadata.create_all(engine)
            return
        except OperationalError:
            if attempt == 29:
                raise
            time.sleep(2)


def _fernet() -> Fernet:
    path = DATA_DIR / "secret.key"
    if not path.exists():
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(Fernet.generate_key())
    return Fernet(path.read_bytes())


def encrypt(value: dict) -> str:
    return _fernet().encrypt(json.dumps(value).encode()).decode()


def decrypt(token: str) -> dict:
    return json.loads(_fernet().decrypt(token.encode()))


DEFAULT_SETTINGS = {"provider": "rules", "model": "", "base_url": "", "auto_investigate": "yes", "api_key": ""}


def get_settings() -> dict:
    with Session() as db:
        return DEFAULT_SETTINGS | {s.key: s.value for s in db.query(Setting)}


def save_settings(values: dict) -> None:
    with Session() as db:
        for key, value in values.items():
            db.merge(Setting(key=key, value=value))
        db.commit()
