# One-click launcher for the local app (S3 status API + patterns API + frontend).
# Usage (PowerShell, from anywhere):
#   powershell -ExecutionPolicy Bypass -File C:\Users\Bryan\Documents\S3-event-research\start_app.ps1
# Everything binds to 127.0.0.1 only. Close the opened windows to stop the servers.
#
# First-time setup on a new machine (the two API virtual environments are not in git):
#   py -3.13 -m venv s3api\.venv;       s3api\.venv\Scripts\python.exe -m pip install -r s3api\requirements.lock
#   py -3.13 -m venv patternsapi\.venv; patternsapi\.venv\Scripts\python.exe -m pip install -r patternsapi\requirements.lock
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

# Each service is identified by a request only it answers correctly, so a foreign program that
# happens to listen on the same port is never mistaken for it.
function Test-Service($probe) {
    try {
        $r = Invoke-WebRequest -Uri $probe.Url -UseBasicParsing -TimeoutSec 3
        return ($r.StatusCode -eq 200 -and $r.Content -like "*$($probe.Expect)*")
    } catch { return $false }
}
function Test-PortBusy([int]$p) { [bool](Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue) }

$servers = @(
    @{ Name = "S3 API"; Port = 8001; Python = "$root\s3api\.venv\Scripts\python.exe"; Module = "s3api.app:app";
       Probe = @{ Url = "http://127.0.0.1:8001/api/s3/calendar?limit=1"; Expect = '"items"' } },
    @{ Name = "patterns API"; Port = 8002; Python = "$root\patternsapi\.venv\Scripts\python.exe"; Module = "patternsapi.app:app";
       Probe = @{ Url = "http://127.0.0.1:8002/api/patterns/status"; Expect = '"latest_report_date"' } },
    @{ Name = "frontend"; Port = 5173; Python = $null; Module = $null;
       Probe = @{ Url = "http://127.0.0.1:5173/"; Expect = "S3" } }
)

# Pre-flight: virtual environments and frontend dependencies.
$missing = @($servers | Where-Object { $_.Python -and -not (Test-Path $_.Python) })
if ($missing.Count -gt 0) {
    foreach ($s in $missing) { Write-Host "Missing virtual environment for $($s.Name): $($s.Python)" -ForegroundColor Red }
    Write-Host "Run the first-time setup commands at the top of this script, then try again." -ForegroundColor Red
    exit 1
}
if (-not (Test-Path "$root\frontend\node_modules")) {
    Write-Host "Installing frontend dependencies (first run)..."
    npm --prefix "$root\frontend" ci
    if ($LASTEXITCODE -ne 0) { Write-Host "npm ci failed (exit $LASTEXITCODE); not starting." -ForegroundColor Red; exit 1 }
}

foreach ($s in $servers) {
    if (Test-Service $s.Probe) { Write-Host "$($s.Name): already running on 127.0.0.1:$($s.Port)"; continue }
    if (Test-PortBusy $s.Port) {
        Write-Host "$($s.Name): port $($s.Port) is used by another program; stop it first." -ForegroundColor Red
        exit 1
    }
    if ($s.Python) {
        $cmd = "& '$($s.Python)' -m uvicorn $($s.Module) --host 127.0.0.1 --port $($s.Port)"
    } else {
        $cmd = "npm --prefix '$root\frontend' run dev"
    }
    Write-Host "Starting $($s.Name) on 127.0.0.1:$($s.Port)..."
    Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$root'; `$host.UI.RawUI.WindowTitle='$($s.Name)'; $cmd"
}

# Wait until every service answers its own probe; open the browser only then.
$deadline = (Get-Date).AddSeconds(60)
do {
    $down = @($servers | Where-Object { -not (Test-Service $_.Probe) })
    if ($down.Count -eq 0) { break }
    Start-Sleep -Milliseconds 700
} while ((Get-Date) -lt $deadline)

if ($down.Count -gt 0) {
    Write-Host ("Not answering after 60 s: " + (($down | ForEach-Object { $_.Name }) -join ", ") + ". Check their windows.") -ForegroundColor Red
    exit 1
}
Write-Host "All services are up." -ForegroundColor Green
Start-Process "http://127.0.0.1:5173"
