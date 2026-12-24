@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0shutdown_after_close.ps1" %*
pause
