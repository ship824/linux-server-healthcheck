"""Readings of every server, in the format Prometheus collects."""
from prometheus_client import CollectorRegistry, generate_latest
from prometheus_client.core import GaugeMetricFamily
from sqlalchemy import func, select

from .db import Anomaly, Server, Session


class Servers:
    def describe(self):
        return []

    def collect(self):
        with Session() as db:
            servers = db.scalars(select(Server)).all()
            open_count = {(s, k): n for s, k, n in db.execute(select(Anomaly.server_id, Anomaly.kind, func.count()).where(Anomaly.resolved_at.is_(None)).group_by(Anomaly.server_id, Anomaly.kind))}
        up = GaugeMetricFamily("healthcheck_up", "1 if the last check reached the server", labels=["server"])
        problems = GaugeMetricFamily("healthcheck_anomalies_open", "Unusual behaviour seen right now", labels=["server", "kind"])
        disk = GaugeMetricFamily("healthcheck_disk_percent", "Disk space used", labels=["server", "mount"])
        simple = {
            "cpu_percent": ("CPU in use", lambda d: d["cpu"]), "memory_percent": ("Memory in use", lambda d: d["mem"]),
            "load1_per_core": ("Load per CPU core, 1 minute", lambda d: d["load"][0] / d["cores"]),
            "network_receive_bytes_per_second": ("Traffic coming in", lambda d: d["rx"]),
            "network_transmit_bytes_per_second": ("Traffic going out", lambda d: d["tx"]),
            "processes": ("Processes running", lambda d: d["procs"]), "uptime_seconds": ("Time since start", lambda d: d["uptime"]),
        }
        gauges = {k: GaugeMetricFamily(f"healthcheck_{k}", text, labels=["server"]) for k, (text, _) in simple.items()}
        for s in servers:
            if not s.checked_at:
                continue
            up.add_metric([s.name], 0 if s.error else 1)
            for kind in ("cpu", "memory", "disk", "network", "process"):
                problems.add_metric([s.name, kind], open_count.get((s.id, kind), 0))
            if s.error or not s.latest:
                continue  # old readings would look like current ones
            for k, (_, read) in simple.items():
                gauges[k].add_metric([s.name], read(s.latest))
            for x in s.latest["disks"]:
                disk.add_metric([s.name, x["mount"]], x["percent"])
        yield from (up, problems, disk, *gauges.values())


registry = CollectorRegistry()
registry.register(Servers())


def text() -> bytes:
    return generate_latest(registry)
