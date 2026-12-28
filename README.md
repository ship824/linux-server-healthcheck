# Server Health Agent

Checks the health of many Linux servers in one go, notices unusual behaviour, finds the likely cause and tells you what to do about it.

## Start

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/), running.

- **Windows:** double-click `start.bat`
- **WSL, Linux or Mac:** run `./start.sh`

The app opens at http://localhost:8080. Add your servers, or choose **Try it with practice servers** to see how it works first.
To stop it, run `docker compose down`. Your servers and their history are kept.

## What it does

- **Checks all servers together**, every minute and whenever you ask: CPU, memory, disks, network, load, uptime, processes and internet connection.
- **Learns what is normal for each server** and reports unusually high CPU use, sudden memory use, fast disk growth, abnormal traffic and unusual processes. Learning takes 20 checks; until then only clear limits are used.
- **Investigates problems by itself:** it takes fresh readings, examines processes, reads the logs, looks closer where needed, and writes a report with likely causes and recommended actions.

It only reads. It never changes a server, and nothing is installed on one. Each server needs SSH and bash. An ordinary user is enough; to let it read the system logs too, run `sudo usermod -aG adm,systemd-journal USERNAME` on the server.

## How it is built

| Part | Used for |
|---|---|
| Python, FastAPI (`backend/app`) | API, and running the checks over SSH |
| LangGraph (`agent.py`) | The troubleshooting agent and its steps |
| scikit-learn (`anomaly.py`) | Isolation Forest for unusual behaviour, linear regression for disk growth |
| React (`frontend/src`) | The interface |
| PostgreSQL | Servers, readings, problems and reports |
| Prometheus | Collects every reading from the app's `/metrics`; the agent reads the last hour from it |
| Grafana | Detailed charts at http://localhost:3000 |
| Bash (`check.sh`) | The health check that is run on each server |

```
React UI -> FastAPI -> check.sh over SSH -> your servers
               |-> scikit-learn: is this unusual?
               |-> LangGraph agent: why, and what to do?
               |-> PostgreSQL
               '-> /metrics -> Prometheus -> Grafana
```

Without any setup, causes come from built-in rules. In **Settings** you can connect Claude, OpenAI or a local Ollama model instead.

## Good to know

- The app has no login of its own, so it is only reachable from your own computer. Do not open its ports to a network.
- Passwords and keys are stored encrypted. The key to them is in the `app-data` Docker volume.
- If a port is taken, choose another: `APP_PORT=8090 ./start.sh` (also `GRAFANA_PORT`, `PROMETHEUS_PORT`).

## Only the script

The original single-server check still works by itself, without Docker:

```
chmod +x check.sh
./check.sh
```

Author: Shipra Sodhou
