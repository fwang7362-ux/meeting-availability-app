@echo off
cd /d C:\AnnWang_CPP\Codex\Project1

if not exist .venv (
  echo Virtual environment not found.
  echo Create it first with: python -m venv .venv
  pause
  exit /b 1
)

call .venv\Scripts\activate.bat
python launch_app.py

pause
