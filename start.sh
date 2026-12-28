#!/bin/bash
# Starts everything and opens the app in your browser.
cd "$(dirname "$0")" || exit 1

if ! docker info > /dev/null 2>&1; then
    echo "Docker is not running. Start Docker Desktop, wait until it says it is running, then try again."
    echo "On WSL, also turn on: Docker Desktop > Settings > Resources > WSL integration."
    exit 1
fi

echo "Starting. The first time takes a few minutes, because the parts have to be downloaded."
if ! docker compose up -d --build --wait; then
    echo "It could not start. The messages above say why. A common reason is that port 8080, 3000 or 9090 is in use;"
    echo "choose another one like this:  APP_PORT=8090 ./start.sh"
    exit 1
fi

url="http://localhost:${APP_PORT:-8080}"
echo "Ready: $url"
if command -v explorer.exe > /dev/null 2>&1; then explorer.exe "$url"
elif command -v xdg-open > /dev/null 2>&1; then xdg-open "$url" > /dev/null 2>&1
fi
exit 0
