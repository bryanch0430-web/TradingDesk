# Shuts this PC down after the US market closes, so the paper desk can finish its session while you sleep.
# The desk sells same-day trades 30 to 2 minutes before the close (04:30 to 04:58 Taipei in winter); a PC that is
# switched off earlier keeps them overnight.
# Usage: double-click shutdown_after_close.bat before going to bed. To cancel:  shutdown /a
#   -DryRun   only show what would happen
#   -NowUtc   pretend it is this time, e.g. 2026-12-28T17:00:00Z (always a dry run)
param(
    [switch]$DryRun,
    [ValidateRange(5, 120)][int]$MinutesAfterClose = 15,
    [string]$NowUtc = ""
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$py = "$root\.venv\Scripts\python.exe"
if ($NowUtc) { $DryRun = $true }

# Seconds until shutdown and the close time, from the desk's own calendar (holidays, half days and summer time included).
# Exit code 3 = no US session is open now or opens within 12 hours.
$code = @'
import datetime as dt, sys
from event_desk import calendar as cal
now = dt.datetime.fromisoformat(sys.argv[1].replace('Z', '+00:00')) if sys.argv[1] != 'now' else dt.datetime.now(dt.timezone.utc)
day = cal.next_trading_day(now.astimezone(cal.NY).date(), inclusive=True)
opened, closes = cal.session_bounds_utc(day)
if closes <= now or opened - now > dt.timedelta(hours=12):
    sys.exit(3)
print(int((closes - now).total_seconds()) + 60 * int(sys.argv[2]), closes.isoformat())
'@
$when = if ($NowUtc) { $NowUtc } else { "now" }
Push-Location $root
try { $out = $code | & $py - $when $MinutesAfterClose } finally { Pop-Location }
if ($LASTEXITCODE -eq 3) {
    Write-Host "No US session is open now or opens within 12 hours. Nothing was scheduled." -ForegroundColor Yellow
    exit 0
}
if ($LASTEXITCODE -ne 0 -or -not $out) {
    Write-Host "Could not read the market calendar. Nothing was scheduled." -ForegroundColor Red
    exit 1
}
$parts = "$out".Trim() -split "\s+"
$seconds = [int]$parts[0]
$close = [DateTimeOffset]::Parse($parts[1], [Globalization.CultureInfo]::InvariantCulture).LocalDateTime
$at = $close.AddMinutes($MinutesAfterClose)
Write-Host ("US market closes {0:yyyy-MM-dd HH:mm}. This PC shuts down {1:yyyy-MM-dd HH:mm} (local time)." -f $close, $at)

$worker = Get-CimInstance Win32_Process -Filter "Name like 'python%.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*-m event_desk worker*" }
if (-not $worker) { Write-Host "WARNING: the desk worker is not running. Start it with start_desk_all.bat." -ForegroundColor Yellow }

if ($DryRun) {
    Write-Host "Dry run: nothing was scheduled."
    exit 0
}
# With a delay, Windows closes open programs by force at that time.
shutdown.exe /s /t $seconds /c "Paper desk session finished. Cancel with: shutdown /a"
if ($LASTEXITCODE -eq 1190) {
    Write-Host "A shutdown is already scheduled. To change it, run  shutdown /a  first." -ForegroundColor Yellow
    exit 1
}
if ($LASTEXITCODE -ne 0) {
    Write-Host "Windows refused the shutdown (code $LASTEXITCODE). Nothing was scheduled." -ForegroundColor Red
    exit 1
}
Write-Host "Scheduled. Save your open work now: programs are closed by force. To cancel, run  shutdown /a" -ForegroundColor Green
