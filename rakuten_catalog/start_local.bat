@echo off
setlocal
cd /d "%~dp0"
start "" "http://127.0.0.1:8765"
py -3 server.py
if errorlevel 1 (
  echo.
  echo Could not start Python. Install Python 3, then run this file again.
  pause
)
