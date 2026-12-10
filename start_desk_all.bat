@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start_desk.ps1" -WithWorker %*
if errorlevel 1 pause
