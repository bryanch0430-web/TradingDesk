"""Project paths. All paths are absolute and derived from the repo root."""

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
RAW = DATA / "raw"
RAW_CALENDAR = RAW / "calendar"
RAW_DAILY = RAW / "daily"
RAW_MINUTE = RAW / "minute"
RAW_OFFICIAL = RAW / "official_price"
CLEANED = DATA / "cleaned"
FORWARD = DATA / "forward"
LOGS = ROOT / "logs"
REPORTS = ROOT / "reports"

RUN_LOG = LOGS / "trial_and_data_access_log.jsonl"
RAW_MANIFEST = LOGS / "raw_download_manifest.jsonl"
FREEZE_ARCHIVE = LOGS / "freeze_archive_sha256.txt"

ALL_DIRS = [
    RAW_CALENDAR,
    RAW_DAILY,
    RAW_MINUTE,
    RAW_OFFICIAL,
    CLEANED,
    FORWARD,
    LOGS,
    REPORTS,
]

# Date boundaries from the spec (Appendix A development_dates / execution_calibration_dates).
AMEX_START = "1999-03-10"
AMEX_END = "2004-11-30"
DEV_START = "2004-12-01"
DEV_END = "2024-11-14"
CAL_START = "2024-11-15"
CAL_END = "2026-11-13"
# Hard upper bound: stage 1 never reads data after the end of the execution-calibration period.
STAGE1_DATE_MAX = CAL_END
