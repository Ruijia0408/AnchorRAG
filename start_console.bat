@echo off
setlocal
chcp 65001 >nul
set "ROOT=%~dp0"
if exist "%ROOT%runtime\python.exe" (
    set "PY=%ROOT%runtime\python.exe"
) else if exist "%ROOT%.venv\Scripts\python.exe" (
    set "PY=%ROOT%.venv\Scripts\python.exe"
) else if exist "%ROOT%runtime\Scripts\python.exe" (
    set "PY=%ROOT%runtime\Scripts\python.exe"
) else (
    set "PY=python"
)
if /I "%~1"=="--test" (
    "%PY%" -X utf8 "%ROOT%control.py" --test
) else (
    "%PY%" -X utf8 "%ROOT%control.py"
)
