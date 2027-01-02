@echo off
setlocal
chcp 65001 >nul
set "ROOT=%~dp0"
if exist "%ROOT%runtime\pythonw.exe" (
    start "" "%ROOT%runtime\pythonw.exe" -X utf8 "%ROOT%record_viewer.py"
) else if exist "%ROOT%.venv\Scripts\pythonw.exe" (
    start "" "%ROOT%.venv\Scripts\pythonw.exe" -X utf8 "%ROOT%record_viewer.py"
) else if exist "%ROOT%runtime\Scripts\pythonw.exe" (
    start "" "%ROOT%runtime\Scripts\pythonw.exe" -X utf8 "%ROOT%record_viewer.py"
) else (
    start "" pythonw -X utf8 "%ROOT%record_viewer.py"
)
