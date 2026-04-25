@echo off
setlocal

set ROOT=%~dp0..
set PY=%ROOT%\.venv\Scripts\python.exe

if not exist "%PY%" (
  echo No .venv found. Run scripts\setup.ps1 (or setup.bat) first.
  exit /b 1
)

"%PY%" "%ROOT%\gui.py"
