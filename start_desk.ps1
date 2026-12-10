# Launcher for the Event-Driven Desk API (127.0.0.1:8003) + Vite frontend (127.0.0.1:5173).
# Usage:
#   powershell -ExecutionPolicy Bypass -File C:\Users\Bryan\Documents\market-lab\start_desk.ps1
#   or double-click start_desk.bat (UI + API) / start_desk_all.bat (UI + API + background worker).
param(
    [switch]$WithWorker,
    [switch]$NoBrowser
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$py = "$root\.venv\Scripts\python.exe"
if (-not (Test-Path $py)) {
    Write-Host "Missing root virtual environment: $py" -ForegroundColor Red
    exit 1
}
if (-not (Test-Path "$root\frontend\node_modules")) {
    npm --prefix "$root\frontend" ci
    if ($LASTEXITCODE -ne 0) { exit 1 }
}

function Test-Service($url, $expect) {
    try {
        $r = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 3
        return ($r.StatusCode -eq 200 -and $r.Content -like "*$expect*")
    } catch { return $false }
}

if (-not (Test-Service "http://127.0.0.1:8003/api/desk/health" '"status"')) {
    Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$root'; `$host.UI.RawUI.WindowTitle='Desk API'; & '$py' -m event_desk api"
}
if (-not (Test-Service "http://127.0.0.1:5173/" 'id="root"')) {
    Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$root'; `$host.UI.RawUI.WindowTitle='frontend'; npm --prefix '$root\frontend' run dev"
}
if ($WithWorker) {
    $existingWorker = Get-CimInstance Win32_Process -Filter "Name like 'python%.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like "*-m event_desk worker*" }
    if (-not $existingWorker) {
        Start-Process powershell -ArgumentList "-NoExit", "-Command", "Set-Location '$root'; `$host.UI.RawUI.WindowTitle='Desk Worker'; & '$py' -m event_desk worker"
    }
}

$deadline = (Get-Date).AddSeconds(45)
do {
    if ((Test-Service "http://127.0.0.1:8003/api/desk/health" '"status"') -and (Test-Service "http://127.0.0.1:5173/" 'id="root"')) {
        Write-Host "Desk API and frontend are up." -ForegroundColor Green
        if (-not $NoBrowser) {
            Start-Process "http://127.0.0.1:5173"
        }
        exit 0
    }
    Start-Sleep -Milliseconds 600
} while ((Get-Date) -lt $deadline)

Write-Host "Timed out waiting for Desk API / frontend." -ForegroundColor Red
exit 1
