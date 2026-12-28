@echo off
rem Double-click to start everything and open the app in your browser.
cd /d "%~dp0"
docker info >nul 2>&1
if errorlevel 1 (
  echo Docker is not running. Start Docker Desktop, wait until it is running, then try again.
  pause
  exit /b 1
)
echo Starting. The first time takes a few minutes, because the parts have to be downloaded.
docker compose up -d --build --wait
if errorlevel 1 (
  echo It could not start. The messages above say why.
  pause
  exit /b 1
)
start "" http://localhost:8080
