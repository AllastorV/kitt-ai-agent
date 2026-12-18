@echo off
cd /d "%~dp0"
set PYTHONUTF8=1
set PY=python
if exist "%~dp0.venv\Scripts\python.exe" set PY="%~dp0.venv\Scripts\python.exe"
%PY% tests\live\run.py %*
pause
