"""Built-in troubleshooting knowledge. Used when no AI model is connected, and as the fallback when one fails."""
import re
from shlex import quote

BACKUP = re.compile(r"rsync|tar|gzip|zstd|xz|pigz|restic|borg|pg_dump|mysqldump|rclone")
UPDATES = re.compile(r"apt|dpkg|dnf|yum|unattended|packagekit|snapd")
DATABASE = re.compile(r"postgres|mysqld|mariadbd|mongod")
WEB = re.compile(r"nginx|apache|httpd|php-fpm|gunicorn|uwsgi|node$")
MINER = re.compile(r"kdevtmpfsi|kinsing|xmrig|minerd|cpuminer|kthreadd[^\]]*i$", re.I)


def cause(title, likelihood, *evidence):
    return {"title": title, "likelihood": likelihood, "evidence": [e for e in evidence if e]}


def action(title, why, command=None, careful=False):
    return {"title": title, "why": why, "command": command, "careful": careful}


def _lines(text: str, pattern: str) -> list[str]:
    return [l.strip()[:220] for l in text.splitlines() if re.search(pattern, l, re.I)]


def diagnose(state: dict) -> dict:
    """Returns causes, actions, a summary, and what else is worth looking at before being sure."""
    d, ev = state["snapshot"], state["evidence"]
    kinds = {p["kind"] for p in state["problems"]}
    procs = d["processes"]
    by_cpu = max(procs, key=lambda p: p["cpu"], default=None)
    by_mem = max(procs, key=lambda p: p["mem"], default=None)
    causes, actions, more = [], [], []

    def look_at(p):
        """Details of one process; asks for them on the first round."""
        key = f"process:{p['pid']}"
        if key not in ev:
            more.append(key)
        return ev.get(key, "")

    def unit_of(details):
        m = re.search(r"^Service: (\S+\.service)", details, re.M)
        return m.group(1) if m and re.fullmatch(r"[\w.@:-]+", m.group(1)) else None

    if kinds & {"cpu", "process"} and by_cpu and by_cpu["cpu"] >= 40:
        p, details = by_cpu, look_at(by_cpu)
        share = p["cpu"] / (d["cores"] * 100) * 100
        fact = f"{p['name']} (process {p['pid']}, user {p['user']}) is using {p['cpu']:.0f}% of one core, {share:.0f}% of the whole server."
        same = [x for x in procs if x["name"] == p["name"]]
        copies = f"{len(same)} copies of it are running, using {sum(x['cpu'] for x in same):.0f}% together." if len(same) > 1 else None
        its_errors = _lines(ev.get("errors", ""), rf"\[{p['pid']}\]")
        unit = unit_of(details)
        in_tmp = re.search(r"Program file: (/(?:tmp|var/tmp|dev/shm)/\S*)", details) or re.match(r"/(?:tmp|var/tmp|dev/shm)/", p["command"])
        if MINER.search(p["name"]) or in_tmp:
            failed = _lines(ev.get("logins", ""), "failed password|invalid user")
            known = bool(MINER.search(p["name"]))
            causes.append(cause(f"{p['name']} may be unwanted software, such as a crypto miner" if known else f"{p['name']} is an unusual program running from a temporary folder", "high" if known else "medium", fact, copies,
                                f"It runs from a temporary folder, which normal software rarely does: {p['command'][:120]}" if in_tmp else None,
                                f"{len(failed)} failed login attempts are in the recent log." if len(failed) >= 5 else None))
            actions += [action("Look at what the program is and who started it", "Confirm it is unwanted before stopping it.", f"sudo ls -l /proc/{p['pid']}/exe && ps -fp {p['pid']}"),
                        action("Check for scheduled jobs that would restart it", "This kind of program usually adds itself to cron.", f"sudo crontab -l -u {quote(p['user'])}; ls -la /etc/cron.d"),
                        action("Stop the program", "This frees the CPU, but keep a copy of the file if you need to investigate further.", f"sudo kill {p['pid']}", True),
                        action("Treat the server as compromised" if known else "If nobody on your team started it, treat the server as compromised", "Change its passwords and SSH keys, and rebuild it from a clean image if you can.")]
        elif its_errors:
            causes.append(cause(f"{p['name']} is stuck repeating a failing task", "high", fact, f"Its log shows: {its_errors[-1]}",
                                f"It has been running for {p['running_for']}." if p["running_for"] != "-" else None))
            actions += [action("Fix the error shown in its log", "Restarting alone will only bring the loop back.", f"sudo journalctl _PID={p['pid']} -n 50 --no-pager"),
                        action(f"Restart {unit}" if unit else f"Stop {p['name']}", "This ends the loop and frees the CPU. Work in progress is lost.",
                               f"sudo systemctl restart {unit}" if unit else f"sudo kill {p['pid']}", True),
                        action("Add a pause between retries", "A program that waits before trying again cannot use up the CPU this way.")]
        elif BACKUP.search(p["name"]):
            causes.append(cause("A backup or compression job is running", "high", fact))
            actions += [action("Let it finish, then check again", "The load should drop by itself.", f"ps -o etime,args -p {p['pid']}"),
                        action("Lower its priority", "Other programs then go first.", f"sudo renice 15 -p {p['pid']}", True)]
        elif UPDATES.search(p["name"]):
            causes.append(cause("System updates are being installed", "high", fact))
            actions.append(action("Wait for the updates to finish", "Stopping them half way can leave packages broken."))
        elif DATABASE.search(p["name"]):
            causes.append(cause("The database is running heavy queries", "medium", fact))
            actions.append(action("List the queries running now", "A slow query without an index is the usual reason.",
                                  "sudo -u postgres psql -c \"select pid, now()-query_start as running, left(query,80) from pg_stat_activity where state='active' order by 2 desc\""
                                  if "postgres" in p["name"] else "sudo mysql -e 'show full processlist'"))
        elif WEB.search(p["name"]) or sum(x["name"] == p["name"] for x in procs) >= 4:
            causes.append(cause(f"More requests than usual are reaching {p['name']}", "medium", fact))
            actions.append(action("See who is connected", "One address with very many connections points to a bot or an attack.",
                                  "ss -Htn state established | awk '{print $NF}' | sed 's/:[0-9]*$//' | sort | uniq -c | sort -nr | head"))
            if "network" not in ev:
                more.append("network")
        elif p["name"].startswith("kswapd"):
            causes.append(cause("The server is out of memory and busy swapping", "high", fact, f"Memory in use: {d['mem']:.0f}%."))
        else:
            causes.append(cause(f"{p['name']} is using most of the CPU", "high" if share >= 50 else "medium", fact, copies,
                                f"Command: {p['command'][:140]}", f"It has been running for {p['running_for']}." if p["running_for"] != "-" else None))
            actions += [action(f"Check what {p['name']} is working on", "Decide whether this work is expected before stopping it.", f"ps -fp {p['pid']}; sudo journalctl _PID={p['pid']} -n 50 --no-pager"),
                        action("Lower its priority if it is expected", "It keeps running, but other programs go first.", f"sudo renice 10 -p {p['pid']}", True),
                        action("Stop it if it is not expected", "Work in progress is lost.", f"sudo systemctl stop {unit}" if unit else f"sudo kill {p['pid']}", True)]
    elif kinds & {"cpu"}:
        if d.get("iowait", 0) >= 15:
            causes.append(cause("Programs are waiting for a slow disk", "medium", f"{d['iowait']:.0f}% of CPU time is spent waiting for the disk."))
            actions.append(action("See which program uses the disk", "Heavy reading or writing slows everything else.", "sudo iotop -obn 1 | head -n 15"))
        else:
            causes.append(cause("Many small processes share the load", "low", f"CPU use is {d['cpu']:.0f}%, but no single process stands out.", f"{d['procs']} processes are running."))
            actions.append(action("Watch the processes for a minute", "Short-lived processes only show up over time.", "top -d 2"))
    elif "process" in kinds:
        names: dict = {}
        for line in ev.get("processes", "").splitlines()[1:]:
            words = line.split(None, 7)
            if words:
                names[words[-1].split()[0]] = names.get(words[-1].split()[0], 0) + 1
        top = max(names.items(), key=lambda x: x[1], default=None)
        causes.append(cause("Something is starting many processes", "medium", f"{d['procs']} processes are running.",
                            f"{d['zombies']} have finished but were not cleaned up by their parent." if d.get("zombies") else None,
                            f"The most common in the busiest 25 is {top[0]} ({top[1]} times)." if top and top[1] > 2 else None))
        actions.append(action("Count processes by name", "The name with the highest count is where to look.", "ps -eo comm= | sort | uniq -c | sort -nr | head"))

    if "memory" in kinds and by_mem:
        p, details = by_mem, look_at(by_mem)
        unit, oom = unit_of(details), _lines(ev.get("kernel", ""), "out of memory|killed process|oom")
        big = p["mem"] >= 20
        causes.append(cause(f"{p['name']} is holding a large share of memory" if big else "Memory is spread over many programs", "high" if big else "medium",
                            f"{p['name']} (process {p['pid']}) holds {p['mem']:.0f}% of all memory.", f"Command: {p['command'][:140]}",
                            f"The kernel has already stopped a program to free memory: {oom[-1]}" if oom else None,
                            f"Swap is {d['swap']:.0f}% full." if d.get("swap", 0) >= 50 else None))
        actions += [action("Watch whether its memory keeps growing", "Steady growth means a memory leak; a flat line means it simply needs this much.", f"watch -n 5 ps -o rss,etime,cmd -p {p['pid']}"),
                    action(f"Restart {unit or p['name']}", "This gives the memory back at once. Users may notice a short interruption.",
                           f"sudo systemctl restart {unit}" if unit else f"sudo kill {p['pid']}", True),
                    action("Set a memory limit, or add memory", "A limit keeps one program from taking the whole server down with it.", f"sudo systemctl set-property {unit} MemoryMax=60%" if unit else None, bool(unit))]

    if "disk" in kinds:
        disk = max(d["disks"], key=lambda x: x["percent"], default={"mount": "/", "percent": 0})
        listing = ev.get("disk")
        if listing is None:
            more.append("disk")
        parts = (listing or "").split("Large files changed")
        folders = [l.split("\t") for l in parts[0].splitlines() if re.match(r"\d+\t/.+", l)]
        # The deepest folder that still holds most of what its parent holds
        folder = next(((k, f) for k, f in sorted(((int(k), f) for k, f in folders if f != "/"), key=lambda x: (-x[1].count("/"), -x[0]))
                       if k >= 0.6 * max(int(k2) for k2, f2 in folders if f2 != "/")), None) if any(f != "/" for _, f in folders) else None
        files = [l.split("\t") for l in (parts[1] if len(parts) > 1 else "").splitlines() if re.match(r"\d+\t/", l)]
        logs = [f for _, f in files if "/log" in f or f.endswith(".log")]
        if logs:
            causes.append(cause("A log file is growing without being cleaned up", "high", f"{logs[0]} is {int(files[0][0]) / 1024**2:.1f} GB and changed within the last day.",
                                next(iter(_lines(ev.get("errors", ""), "log level|rotation|debug")), None)))
            actions += [action("Empty the log file", "This frees the space at once and the program can keep writing. The old log lines are lost.", f"sudo truncate -s 0 {quote(logs[0])}", True),
                        action("Turn off debug logging", "Debug logging writes far more than normal running needs."),
                        action("Set up log rotation", "Old logs are then compressed and removed automatically.", "sudo ls /etc/logrotate.d")]
        else:
            where = folder[1] if folder else disk["mount"]
            causes.append(cause(f"{where} is taking up the most space", "medium", f"Disk {disk['mount']} is {disk['percent']:.0f}% full.",
                                f"{folder[1]} holds {folder[0] / 1024**2:.1f} GB." if folder else None,
                                f"The largest file changed today is {files[0][1]}." if files else None))
            actions += [action("Find what can be deleted", "Look at the largest folders first.", f"sudo du -xh --max-depth=2 {quote(where)} | sort -hr | head -n 20"),
                        action("Remove old system logs and package files", "These are safe to delete and often free several GB.", "sudo journalctl --vacuum-size=200M && sudo apt-get clean", True),
                        action("Make the disk larger if everything is needed", "Services start failing when a disk is completely full.")]

    if "network" in kinds:
        listing = ev.get("network")
        if listing is None:
            more.append("network")
        peers = re.findall(r"^\s*(\d+)\s+(\S+)", (listing or "").split("Connections per local port")[0], re.M)
        total = sum(int(n) for n, _ in peers) or 1
        rate = f"{d['rx'] / 1e6:.1f} MB per second in, {d['tx'] / 1e6:.1f} MB per second out."
        job = next((p for p in procs if BACKUP.search(p["name"])), None)
        if job:
            causes.append(cause("A backup or file copy is using the network", "high", rate, f"{job['name']} is running: {job['command'][:120]}"))
            actions.append(action("Let it finish, or limit its speed", "rsync, for example, accepts --bwlimit."))
        elif peers and int(peers[0][0]) >= 50 and int(peers[0][0]) / total >= 0.5:
            n, ip = peers[0]
            causes.append(cause(f"One address, {ip}, is causing most of the traffic", "high", rate, f"{n} of {total} open connections come from {ip}.",
                                next(iter(_lines(ev.get("errors", ""), re.escape(ip))), None)))
            actions += [action("Find out who owns the address", "It may be your own backup, a partner, or a search engine.", f"whois {quote(ip)} | head -n 30"),
                        action("Block the address if you do not know it", "Everything from it will be refused.", f"sudo ufw deny from {quote(ip)}", True),
                        action("Limit requests per visitor in your web server", "This keeps one visitor from slowing everyone down.")]
        else:
            causes.append(cause("More data than usual is moving through the server", "medium", rate, f"The most connections, {peers[0][0]}, are with {peers[0][1]}." if peers else None))
            actions.append(action("See which program uses the network", "This shows traffic per program, live.", "sudo nethogs -t -c 5"))

    for unit in d.get("failed_services", [])[:3]:
        causes.append(cause(f"The service {unit} has failed", "medium" if not kinds else "low", "The system reports it as failed."))
        actions.append(action(f"Read why {unit} stopped", "The last lines usually name the reason.", f"sudo systemctl status {quote(unit)} --no-pager"))

    if any(v.startswith("(The logs could not be read") for v in ev.values()):
        actions.append(action("Let the agent read the logs next time", "The logs often name the cause. Run this with the login the agent uses.", "sudo usermod -aG adm,systemd-journal $USER", True))

    if not causes:
        errors = _lines(ev.get("errors", ""), "error|fail|critical")
        if errors:
            causes.append(cause("The system log contains errors, but the server is running normally", "low", *errors[-3:]))
            actions.append(action("Read the recent errors", "None of them is affecting CPU, memory, disk or network right now.", "sudo journalctl -p err --since '-2h' --no-pager"))
        summary = "Nothing is out of the ordinary right now. " + ("A few log errors are worth reading." if errors else "" if actions else "No action is needed.")
        summary = summary.strip()
    else:
        rank = {"high": 0, "medium": 1, "low": 2}
        causes.sort(key=lambda c: rank[c["likelihood"]])
        lead = {"high": "The most likely cause:", "medium": "A likely cause:", "low": "One possibility:"}[causes[0]["likelihood"]]
        problem = " ".join(f"{p['title']}." for p in state["problems"])
        summary = f"{problem} {lead} {causes[0]['title'][0].lower() if not causes[0]['title'].split()[0][1:].isupper() else causes[0]['title'][0]}{causes[0]['title'][1:]}.".strip()
    return {"summary": summary, "causes": causes, "actions": actions, "need_more": more}
