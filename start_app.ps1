# One-click launcher for the local app (S3 status API + patterns API + frontend).
# Usage (PowerShell, from anywhere):  powershell -ExecutionPolicy Bypass -File C:\Users\Bryan\Documents\S3-event-research\start_app.ps1
# Everything binds to 127.0.0.1 only. Close the opened windows to stop the servers.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

function Test-Port([int]$p) { [bool](Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue) }

$servers = @(
    @{ Name = "S3 API";       Port = 8001; Cmd = "& '$root\s3api\.venv\Scripts\python.exe' -m uvicorn s3api.app:app --host 127.0.0.1 --port 8001" },
    @{ Name = "patterns API"; Port = 8002; Cmd = "& '$root\patternsapi\.venv\Scripts\python.exe' -m uvicorn patternsapi.app:app --host 127.0.0.1 --port 8002" },
    @{ Name = "frontend";     Port = 5173; Cmd = "npm --prefix '$root\frontend' run dev" }
)

if (-not (Test-Path "$root\frontend\node_modules")) {
    Write-Host "Installing frontend dependencies (first run)..."
    npm --prefix "$root\frontend" ci
}

foreach ($s in $servers) {
    if (Test-Port $s.Port) { Write-Host "$($s.Name): already running on port $($s.Port)"; continue }
    Write-Host "Starting $($s.Name) on 127.0.0.1:$($s.Port)..."
    Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$root'; `$host.UI.RawUI.WindowTitle='$($s.Name)'; $($s.Cmd)"
}

$deadline = (Get-Date).AddSeconds(40)
while (-not (Test-Port 5173) -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 500 }
Start-Process "http://127.0.0.1:5173"
