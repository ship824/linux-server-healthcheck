"""Runs check.sh on a server over SSH and turns its output into numbers.

Nothing is installed on the server: the script is streamed to `bash` and only reads information.
"""
import base64
import io
import os
import re
import shlex
import socket
from pathlib import Path

import paramiko

from . import demo
from .db import Server, decrypt

SCRIPT = Path(os.getenv("CHECK_SCRIPT", Path(__file__).resolve().parents[2] / "check.sh"))
KEY_TYPES = (paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.RSAKey)
SECRETS = re.compile(
    r"(?i)((?:pass(?:word|wd|phrase)?|secret|token|api[_-]?key|credential)s?[\"']?\s*(?:[=:]\s*|\s+))(?!for\b|from\b|is\b|was\b)[^\s,;&]+"
    r"|(://[^:/\s]+:)[^@\s]+(?=@)"
)


class CollectError(Exception):
    """A problem the user can act on, in plain words."""


def redact(text: str) -> str:
    """Hide passwords and tokens that appear in command lines and logs."""
    return SECRETS.sub(lambda m: (m.group(1) or m.group(2)) + "***", text)


def load_key(text: str, passphrase: str | None):
    text = text.strip() + "\n"
    for cls in KEY_TYPES:
        try:
            return cls.from_private_key(io.StringIO(text), password=passphrase or None)
        except paramiko.PasswordRequiredException:
            raise CollectError("This private key is protected by a passphrase. Enter it below the key.")
        except (paramiko.SSHException, ValueError, IndexError, UnicodeDecodeError):
            continue
    raise CollectError("That private key could not be read. Paste the whole file, including the BEGIN and END lines, and check the passphrase.")


class _Remember(paramiko.MissingHostKeyPolicy):
    """Remember a server's identity the first time we meet it. Refuse any other identity before logging in."""

    def __init__(self, known: bool):
        self.known = known

    def missing_host_key(self, client, hostname, key):
        if self.known:
            raise paramiko.BadHostKeyException(hostname, key, key)
        client.learned_key = f"{key.get_name()} {key.get_base64()}"


def _run(server: Server, args: list[str], timeout: int) -> str:
    login = decrypt(server.secret) if server.secret else {}
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(_Remember(bool(server.host_key)))
    client.learned_key = None
    if server.host_key:
        kind, data = server.host_key.split()
        entry = server.host if server.port == 22 else f"[{server.host}]:{server.port}"
        client.get_host_keys().add(entry, kind, paramiko.PKey.from_type_string(kind, base64.b64decode(data)))
    try:
        options = {"password": login.get("password")}
        if server.auth == "key":
            options = {"pkey": load_key(login.get("key", ""), login.get("passphrase"))}
        client.connect(server.host, port=server.port, username=server.username, timeout=10, banner_timeout=10,
                       auth_timeout=15, allow_agent=False, look_for_keys=False, **options)
        if client.learned_key:
            server.host_key = client.learned_key
        stdin, stdout, stderr = client.exec_command("bash -s -- " + " ".join(map(shlex.quote, args)), timeout=timeout)
        stdin.write(SCRIPT.read_text())
        stdin.channel.shutdown_write()
        out = stdout.read(2_000_000).decode("utf-8", "replace")
        err = stderr.read(4000).decode("utf-8", "replace")
    except paramiko.BadHostKeyException:
        raise CollectError("This server's identity has changed since the last check, so the check was stopped. "
                           "If you reinstalled or replaced it, choose Edit and save it again to trust it.")
    except paramiko.AuthenticationException:
        what = "key" if server.auth == "key" else "password"
        raise CollectError(f"The server refused the login. Check the username and {what}.")
    except socket.gaierror:
        raise CollectError(f"No server was found at “{server.host}”. Check the address for typing mistakes.")
    except (TimeoutError, socket.timeout):
        raise CollectError("The server did not answer in time. Check that it is switched on and that its firewall allows SSH.")
    except (paramiko.SSHException, OSError, EOFError) as e:
        if isinstance(e, (ConnectionRefusedError, paramiko.ssh_exception.NoValidConnectionsError)):
            raise CollectError(f"Nothing is listening for SSH on port {server.port}. Check the port and that SSH is running.")
        raise CollectError(f"The SSH connection failed: {e or 'connection closed'}.")
    finally:
        client.close()
    if not out.strip():
        raise CollectError(f"The health check could not run on this server. {err.strip()[:200] or 'It needs bash.'}")
    return out


def parse(raw: str) -> dict:
    d = {"disks": [], "processes": [], "failed_services": [], "names": []}
    done = False
    for line in raw.splitlines():
        key, *v = line.split("\t")
        try:
            match key:
                case "host" | "os" | "internet":
                    d[key] = v[0]
                case "cores" | "uptime":
                    d[key] = int(v[0])
                case "cpu" | "iowait":
                    d[key] = max(0.0, min(100.0, float(v[0])))
                case "net":
                    d["rx"], d["tx"] = float(v[0]), float(v[1])
                case "load":
                    d["load"] = [float(x) for x in v[:3]]
                case "mem":
                    total, free = int(v[0]), int(v[1])
                    d |= {"mem_total_kb": total, "mem_free_kb": free, "mem": round(100 * (total - free) / max(total, 1), 1)}
                case "swap":
                    d["swap"] = round(100 * (int(v[0]) - int(v[1])) / int(v[0]), 1) if int(v[0]) else 0.0
                case "disk":
                    size, used, free = int(v[1]), int(v[2]), int(v[3])
                    # a disk with nothing on it, or a small read-only image, says nothing about health
                    if used + free and size >= 500_000:
                        d["disks"].append({"mount": v[0], "size_kb": size, "used_kb": used, "free_kb": free,
                                           "percent": round(100 * used / (used + free), 1)})
                case "procs":
                    d["procs"], d["zombies"] = int(v[0]), int(v[1])
                case "proc":
                    d["processes"].append({"pid": int(v[0]), "user": v[1], "cpu": float(v[2]), "mem": float(v[3]),
                                           "running_for": v[4], "name": v[5], "command": redact(v[6])[:200]})
                case "names":
                    d["names"] = v[0].split()
                case "failed":
                    d["failed_services"].append(v[0])
                case "end":
                    done = True
        except (IndexError, ValueError):
            continue
    if not done or not {"cpu", "mem", "rx", "procs", "load", "cores"} <= d.keys():
        raise CollectError("The health check stopped before it finished. The server may be too busy to answer; try again.")
    d["disk"] = max((x["percent"] for x in d["disks"]), default=0.0)
    return d


def collect(server: Server) -> dict:
    raw = demo.agent_output(server) if server.kind == "demo" else _run(server, ["--agent"], 45)
    return parse(raw)


# The complete list of what the troubleshooting agent may look at. All of it is read-only.
PROBES = {
    "processes": "Full process list, busiest first",
    "errors": "Errors and warnings in the system log, last 2 hours",
    "kernel": "Kernel messages: out of memory, disk and hardware faults",
    "logins": "Recent logins and failed login attempts",
    "services": "Services that have failed",
    "disk": "Largest folders and recently changed large files",
    "network": "Who is connected, and to which ports",
    "cron": "Scheduled jobs that ran recently",
}


def allowed_probe(name: str) -> bool:
    return name in PROBES or re.fullmatch(r"process:\d{1,8}", name) is not None


def investigate(server: Server, probes: list[str]) -> dict[str, str]:
    probes = [p for p in probes if allowed_probe(p)]
    if not probes:
        return {}
    raw = demo.investigate_output(server, probes) if server.kind == "demo" else _run(server, ["--investigate", ",".join(probes)], 90)
    found, current = {}, None
    for line in raw.splitlines():
        if line.startswith("@@ "):
            current = line[3:]
            found[current] = []
        elif current is not None:
            found[current].append(line)
    return {k: redact("\n".join(v).strip())[:6000] or "Nothing found." for k, v in found.items()}
