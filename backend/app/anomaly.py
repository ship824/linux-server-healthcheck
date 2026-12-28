"""Spots unusual behaviour. Each server is compared with its own past, plus a few hard limits.

- Isolation Forest (scikit-learn) learns which combinations of readings are normal for one server.
- The median and spread of each reading say which one is out of line, and by how much.
- Linear regression (scikit-learn) follows each disk and predicts when it will be full.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.linear_model import LinearRegression

LEARN_AFTER = 20  # checks needed before learned detection starts
FEATURES = ("cpu", "mem", "net", "procs", "load")
SPREAD_FLOOR = {"cpu": 2.0, "mem": 1.0, "net": 0.15, "procs": 4.0, "load": 0.05}


@dataclass
class Finding:
    kind: str
    severity: str
    title: str
    detail: str
    value: float
    usual: float | None
    method: str


def features(s) -> list[float]:
    return [s.cpu, s.mem, float(np.log1p(s.rx + s.tx)), s.procs, s.load]


class Baseline:
    """What normal looks like for one server."""

    def __init__(self, samples: list):
        self.count = len(samples)
        self.ready = self.count >= LEARN_AFTER
        if not self.ready:
            return
        x = np.array([features(s) for s in samples], dtype=float)
        self.median = dict(zip(FEATURES, np.median(x, axis=0)))
        mad = np.median(np.abs(x - np.median(x, axis=0)), axis=0) * 1.4826
        self.spread = {f: max(m, SPREAD_FLOOR[f]) for f, m in zip(FEATURES, mad)}
        self.high = dict(zip(FEATURES, np.percentile(x, 99, axis=0)))
        self.forest = IsolationForest(n_estimators=100, random_state=0).fit(x)
        self.cutoff = float(np.percentile(self.forest.score_samples(x), 1))

    def outlier(self, s) -> bool:
        return self.ready and float(self.forest.score_samples([features(s)])[0]) < self.cutoff

    def unusual(self, name: str, value: float, outlier: bool) -> bool:
        """Well above normal alone, or moderately above it while the forest finds the whole picture odd."""
        if not self.ready or value <= self.high[name]:
            return False
        distance = (value - self.median[name]) / self.spread[name]
        return distance >= 6 or (distance >= 3 and outlier)


def size(bytes_: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if bytes_ < 1000 or unit == "GB":
            return f"{bytes_:.0f} {unit}" if unit == "B" or bytes_ >= 100 else f"{bytes_:.1f} {unit}"
        bytes_ /= 1000
    return ""


def _percent_metric(kind, label, value, base: Baseline, feature, outlier, limit, critical, min_rise):
    usual = base.median[feature] if base.ready else None
    learned = usual is not None and value - usual >= min_rise and base.unusual(feature, value, outlier)
    # A server whose normal is already near the limit only counts when it goes past critical
    over = value >= limit and (usual is None or usual < limit - 5 or value >= critical)
    if not (learned or over):
        return None
    compare = f" It normally sits around {usual:.0f}%." if usual is not None else ""
    return Finding(kind, "critical" if value >= critical else "warning", f"{label} is unusually high",
                   f"{value:.0f}% is in use.{compare}", round(value, 1), None if usual is None else round(usual, 1),
                   "learned" if learned else "limit")


def _disk(snapshot: dict, at: datetime, recent: list) -> Finding | None:
    worst = None
    for disk in snapshot["disks"]:
        mount, value = disk["mount"], disk["percent"]
        points = [(s.at, s.disks[mount]) for s in recent if mount in s.disks and s.at < at]
        last_hour = [v for t, v in points if t >= at - timedelta(hours=1)]
        finding = None
        if last_hour and value - min(last_hour) >= 5:
            finding = Finding("disk", "critical" if value >= 90 else "warning", f"Disk {mount} is filling up fast",
                              f"It went from {min(last_hour):.0f}% to {value:.0f}% full within the last hour.", value, round(min(last_hour), 1), "learned")
        elif len(points) >= 15 and (at - points[0][0]) >= timedelta(minutes=30):
            hours = np.array([[(t - at).total_seconds() / 3600] for t, _ in points] + [[0.0]])
            used = np.array([v for _, v in points] + [value])
            line = LinearRegression().fit(hours, used)
            speed = float(line.coef_[0])
            if speed > 0 and value - used[0] >= 1 and line.score(hours, used) >= 0.8:
                left = (100 - value) / speed
                if left <= 24:
                    finding = Finding("disk", "critical" if left <= 4 else "warning", f"Disk {mount} will be full soon",
                                      f"It is {value:.0f}% full and growing by {speed:.1f} points an hour, so it will be full in about {max(1, round(left))} hours.",
                                      value, round(float(used[0]), 1), "learned")
        if not finding and value >= 90:
            finding = Finding("disk", "critical" if value >= 95 else "warning", f"Disk {mount} is almost full",
                              f"{value:.0f}% is used and {size(disk['free_kb'] * 1024)} is left.", value, None, "limit")
        if finding and (worst is None or (finding.severity == "critical", finding.value) > (worst.severity == "critical", worst.value)):
            worst = finding
    return worst


def detect(snapshot: dict, sample, base: Baseline, recent: list, new_names: set[str]) -> list[Finding]:
    """recent: samples from the last three hours. new_names: programs never seen on this server before."""
    outlier = base.outlier(sample)
    found = [
        _percent_metric("cpu", "CPU use", sample.cpu, base, "cpu", outlier, 90, 95, 25),
        _percent_metric("memory", "Memory use", sample.mem, base, "mem", outlier, 90, 95, 12),
        _disk(snapshot, sample.at, recent),
    ]

    traffic = sample.rx + sample.tx
    if base.ready:
        usual = float(np.expm1(base.median["net"]))
        if traffic >= 1_000_000 and traffic >= 4 * usual and base.unusual("net", float(np.log1p(traffic)), outlier):
            way = "coming in" if sample.rx >= sample.tx else "going out"
            found.append(Finding("network", "critical" if traffic >= 20 * max(usual, 1e6) else "warning", "Network traffic is unusually high",
                                 f"{size(traffic)} per second, mostly {way}. It is normally about {size(usual)} per second.", traffic, usual, "learned"))

        busy = [p for p in snapshot["processes"] if p["cpu"] >= 50 and p["name"] in new_names]
        usual_procs = base.median["procs"]
        if busy:
            p = busy[0]
            found.append(Finding("process", "warning", f"A new program, {p['name']}, is working hard",
                                 f"It was never seen on this server before and is using {p['cpu']:.0f}% of one CPU core.", p["cpu"], None, "learned"))
        elif sample.procs - usual_procs >= 40 and sample.procs >= 1.4 * usual_procs and base.unusual("procs", sample.procs, outlier):
            found.append(Finding("process", "warning", "Far more processes than usual are running",
                                 f"{sample.procs} are running. There are normally about {usual_procs:.0f}.", sample.procs, usual_procs, "learned"))
    return [f for f in found if f]
