@echo off
chcp 65001 >nul
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup.ps1" %*
set "SETUP_RESULT=%ERRORLEVEL%"
pause
exit /b %SETUP_RESULT%
