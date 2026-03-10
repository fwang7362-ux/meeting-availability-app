@echo off
cd /d C:\AnnWang_CPP\Codex\Project1

if not exist app.pid (
  echo No running background app PID file was found.
  pause
  exit /b 0
)

set /p APP_PID=<app.pid
taskkill /PID %APP_PID% /F >nul 2>nul
del app.pid >nul 2>nul
echo Background app stop command sent.
pause
