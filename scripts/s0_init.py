"""Step 1.1 / step 0: directories, environment manifest, SHA-256 self-test, audit log init,
and back-fill of the three preflight checks run as one-off shell commands before step 0."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from s3 import audit, paths  # noqa: E402


def git_head() -> str | None:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=paths.ROOT,
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except Exception:  # noqa: BLE001
        return None


def main() -> None:
    audit.ensure_dirs()
    # SHA-256 self-test against a known vector.
    assert (
        audit.sha256_bytes(b"abc")
        == hashlib.sha256(b"abc").hexdigest()
        == ("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
    )

    with audit.run(
        __file__,
        purpose="init: dirs, env manifest, audit log",
        date_range=None,
        symbols=[],
    ) as rec:
        lock = paths.ROOT / "requirements.lock"
        manifest = {
            "created_utc": audit.utc_now_iso(),
            "python": sys.version,
            "executable": sys.executable,
            "requirements_lock_sha256": audit.sha256_file(lock),
            "requirements_lock": lock.read_text(encoding="utf-8").splitlines(),
            "git_head": git_head(),
            "package_sha256": audit.package_hash(),
        }
        out = paths.LOGS / "env_manifest.json"
        out.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        rec.add_output(out)
        for d in paths.ALL_DIRS:
            probe = d / ".write_probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        rec.result("dirs_writable", True)
        rec.result("sha256_selftest", "PASS")

    # Back-fill: preflight checks (performed earlier in the same session as inline commands).
    common = {
        "run_type": "preflight_check_backfill",
        "recorded_utc": audit.utc_now_iso(),
        "performed": "2026-11-14, before step 0, as one-off shell commands (exact time not captured)",
        "script": None,
        "script_sha256": None,
        "date_range_read": None,
        "symbols_read": [],
        "post_event_returns_touched": False,
        "post_event_fields_internal_only": False,
        "secrets_printed": False,
    }
    checks = [
        {
            "check": "env vars present",
            "command": "[Environment]::GetEnvironmentVariable(name, scope).Length (PowerShell)",
            "result": {
                "FRED_API_KEY": {"Process": 32, "User": 32, "Machine": "MISSING"},
                "MASSIVE_API_KEY": {"Process": 32, "User": 32, "Machine": "MISSING"},
            },
            "status": "PASS",
        },
        {
            "check": "minimal HTTP requests (status code only, body discarded)",
            "command": "curl -o /dev/null -w %{http_code}: FRED fred/series?series_id=CPIAUCSL; "
            "Massive v3/reference/tickers/QQQ (Bearer header)",
            "result": {"FRED": 200, "MASSIVE": 200},
            "status": "PASS",
        },
        {
            "check": "port 7497 listening (attempt 1)",
            "command": "Get-NetTCPConnection -LocalPort 7497 -State Listen",
            "result": "NOT LISTENING",
            "status": "FAIL",
        },
        {
            "check": "port 7497 listening (attempt 2, after user enabled TWS API)",
            "command": "Get-NetTCPConnection -LocalPort 7497 -State Listen",
            "result": "LISTEN on :: by process 'tws'",
            "status": "PASS",
        },
    ]
    for c in checks:
        audit.append_manual_record({**common, **c})
    print("init OK; env manifest written; 4 preflight records back-filled")


if __name__ == "__main__":
    main()
