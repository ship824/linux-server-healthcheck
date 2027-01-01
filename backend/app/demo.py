"""Practice servers. They produce the same text check.sh would, so everything after that point is the real thing."""
import random
from datetime import timedelta

PROFILES = {
    "demo-web": dict(cores=4, mem=8, cpu=16, used=41, rx=350_000, tx=900_000, disk=(60, 46), procs=164,
                     apps=[("nginx", "www-data", "nginx: worker process", 4, 1.2), ("php-fpm", "www-data", "php-fpm: pool www", 9, 3.4), ("sshd", "root", "sshd: /usr/sbin/sshd -D", 0, 0.1)]),
    "demo-database": dict(cores=8, mem=32, cpu=24, used=63, rx=700_000, tx=1_600_000, disk=(400, 58), procs=231,
                          apps=[("postgres", "postgres", "postgres: checkpointer", 11, 22.0), ("postgres-query", "postgres", "postgres: app shop 10.0.1.12 SELECT", 19, 8.1), ("sshd", "root", "sshd: /usr/sbin/sshd -D", 0, 0.1)]),
    "demo-app": dict(cores=4, mem=16, cpu=21, used=48, rx=260_000, tx=310_000, disk=(120, 37), procs=189,
                     apps=[("java", "app", "java -Xmx6g -jar orders.jar", 24, 28.0), ("redis-server", "redis", "redis-server 127.0.0.1:6379", 3, 2.6), ("sshd", "root", "sshd: /usr/sbin/sshd -D", 0, 0.1)]),
}
FAULTS = ("cpu", "memory", "disk", "network", "process")


def profile(name: str) -> dict:
    """A practice copy of one of your own servers behaves like an ordinary web server."""
    return PROFILES.get(name, PROFILES["demo-web"])


def _numbers(name: str, fault: str | None, rnd: random.Random) -> dict:
    p = profile(name)
    n = {"cpu": max(1, rnd.gauss(p["cpu"], 2.2)), "mem": rnd.gauss(p["used"], 0.9), "rx": p["rx"] * rnd.uniform(.6, 1.5),
         "tx": p["tx"] * rnd.uniform(.6, 1.5), "disk": p["disk"][1] + rnd.uniform(-.05, .05), "procs": p["procs"] + rnd.randint(-5, 5)}
    if fault == "cpu":
        n["cpu"] = rnd.uniform(94, 98)
    elif fault == "memory":
        n["mem"] = rnd.uniform(92, 94)
    elif fault == "disk":
        n["disk"] += 33
    elif fault == "network":
        n["rx"], n["tx"] = rnd.uniform(38e6, 44e6), rnd.uniform(5e6, 6e6)
        n["cpu"] += 9
    elif fault == "process":
        n["cpu"] += 100 / p["cores"] * 1.9
        n["cpu"] = min(n["cpu"], 88)
    return n


def history_row(name: str, rnd: random.Random) -> dict:
    n, p = _numbers(name, None, rnd), profile(name)
    return dict(cpu=round(n["cpu"], 1), mem=round(n["mem"], 1), disk=round(n["disk"], 1), rx=n["rx"], tx=n["tx"],
                load=n["cpu"] / 100, procs=n["procs"], disks={"/": round(n["disk"], 1)})


def names(name: str) -> list[str]:
    return [a[0] for a in profile(name)["apps"]] + ["systemd", "cron", "bash", "dbus-daemon"]


def _extra(server) -> tuple | None:
    """The process behind the simulated problem: name, user, command, cpu, memory."""
    p = profile(server.name)
    return {
        "cpu": ("python3", "app", "python3 /opt/reports/export_report.py --all", p["cores"] * 74.0, 3.1),
        "memory": ("java", "app", "java -jar /opt/import/import-worker.jar", 14.0, 47.5),
        "disk": ("app-logger", "app", "/opt/app/app-logger --level debug", 6.0, 0.8),
        "process": ("kdevtmpfsi", "www-data", "/tmp/.x/kdevtmpfsi", 190.0, 9.0),
    }.get((server.fault or {}).get("kind"))


def agent_output(server) -> str:
    p, rnd, kind = profile(server.name), random.Random(), (server.fault or {}).get("kind")
    n = _numbers(server.name, kind, rnd)
    mem_kb, disk_kb = p["mem"] * 1024**2, p["disk"][0] * 1024**2
    used = int(disk_kb * n["disk"] / 100)
    load = n["cpu"] / 100 * p["cores"]
    rows = [["host", server.name], ["os", "Ubuntu 24.04 LTS (simulated)"], ["cores", p["cores"]], ["uptime", 86400 * 23 + 4100],
            ["cpu", f"{n['cpu']:.1f}"], ["iowait", f"{rnd.uniform(0, 1.5):.1f}"], ["net", int(n["rx"]), int(n["tx"])],
            ["load", f"{load:.2f}", f"{load * .9:.2f}", f"{load * .7:.2f}"], ["mem", mem_kb, int(mem_kb * (100 - n["mem"]) / 100)],
            ["swap", 2097152, 2097152 if kind != "memory" else 400000], ["disk", "/", disk_kb, used, disk_kb - used], ["procs", n["procs"], 0]]
    procs = [(9000, *_extra(server), "14:22")] if _extra(server) else []
    procs += [(1200 + i, a[0], a[1], a[2], a[3] * rnd.uniform(.8, 1.2), a[4], "23-01:08:20") for i, a in enumerate(p["apps"])]
    rows += [["proc", pid, user, f"{cpu:.1f}", f"{mem:.1f}", since, name, cmd] for pid, name, user, cmd, cpu, mem, since in procs]
    rows.append(["names", " ".join(names(server.name) + [x[1] for x in procs])])
    rows += [["internet", "online"], ["end", "ok"]]
    return "\n".join("\t".join(map(str, r)) for r in rows)


def investigate_output(server, probes: list[str]) -> str:
    from .db import now
    kind = (server.fault or {}).get("kind")
    t = lambda minutes: (now() - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%S")
    x = _extra(server)
    found = {
        "processes": "PID USER %CPU %MEM COMMAND\n" + (f"9000 {x[1]} {x[3]} {x[4]} {x[2]}" if x else "") + "".join(
            f"\n{1200 + i} {a[1]} {a[3]} {a[4]} {a[2]}" for i, a in enumerate(profile(server.name)["apps"])),
        "errors": {"cpu": "\n".join(f"{t(m)} {server.name} export_report[9000]: ERROR database timeout, retrying immediately (attempt {9120 - m * 611})" for m in (12, 8, 4, 1)),
                   "memory": f"{t(6)} {server.name} import-worker[9000]: WARN heap usage above 90%, batch size 500000 rows",
                   "disk": f"{t(9)} {server.name} app-logger[9000]: warning: log level is DEBUG, rotation is disabled",
                   "network": "\n".join(f"{t(m)} {server.name} nginx[1200]: [error] limiting requests, client: 203.0.113.44, request: \"GET /search\"" for m in (9, 6, 3, 1))}.get(kind, ""),
        "kernel": f"{t(3)} {server.name} kernel: Out of memory: Killed process 8871 (java) total-vm:9120044kB" if kind == "memory" else "",
        "logins": "\n".join(f"{t(40 - m)} {server.name} sshd[88{m}]: Failed password for invalid user admin from 203.0.113.9 port 4{m}122" for m in range(10, 24)) if kind == "process" else "",
        "disk": "Largest folders (KB):\n" + ("41230112\t/var/log\n40980004\t/var/log/app\n" if kind == "disk" else "") + "8120000\t/usr\n5100220\t/var/lib\nLarge files changed in the last day (KB):\n" + ("40961220\t/var/log/app/debug.log" if kind == "disk" else ""),
        "network": "Connections per remote address:\n" + ("    912 203.0.113.44\n" if kind == "network" else "") + "     14 10.0.1.12\n      9 10.0.1.15\nConnections per local port:\n    " + ("926 443" if kind == "network" else "21 443"),
        "cron": "", "services": "",
    }
    out = []
    for probe in probes:
        text = found.get(probe, "")
        if probe.startswith("process:"):
            folder = {"process": "/tmp/.x/kdevtmpfsi", "cpu": "/usr/bin/python3.12", "disk": "/opt/app/app-logger"}.get(kind, "/usr/bin/java")
            text = f"{x[2]}\nProgram file: {folder}\nService: {'' if kind == 'process' else 'app.service'}" if x and probe == "process:9000" else "Nothing unusual about this process."
        out.append(f"@@ {probe}\n{text}")
    return "\n".join(out)
