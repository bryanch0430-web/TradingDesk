"""Paths and settings. All timestamps are UTC internally; Asia/Taipei is used for display only."""

from __future__ import annotations

import datetime as dt
import logging
import math
import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

from event_desk import calendar, exit_incident, plan_update, release_guard

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
PKG = Path(__file__).resolve().parent
DATA = ROOT / "data" / "desk"
LOGS = ROOT / "logs" / "desk"
PRICES = DATA / "prices"
INTRADAY_PRICES = DATA / "intraday"
NEWS = DATA / "news"
DECISIONS = DATA / "decisions"
REPORTS = DATA / "reports"
HOLDINGS = DATA / "holdings.csv"
DB_PATH = DATA / "desk.db"
ENV_FILE = DATA / ".env"
RUN_LOG = LOGS / "run_log.jsonl"
CONFIG = PKG / "config" / "desk.toml"

NY = ZoneInfo("America/New_York")
TAIPEI = ZoneInfo("Asia/Taipei")
KEY_ENVS = ("DESK_MASSIVE_API_KEY", "MASSIVE_API_KEY")  # names only; values are never logged
FINNHUB_KEY_ENVS = ("DESK_FINNHUB_API_KEY", "FINNHUB_API_KEY")
FRED_KEY_ENVS = ("DESK_FRED_API_KEY", "FRED_API_KEY")
ALPACA_KEY_ENVS = ("DESK_ALPACA_API_KEY", "APCA_API_KEY_ID", "ALPACA_API_KEY")
ALPACA_SECRET_ENVS = ("DESK_ALPACA_SECRET_KEY", "APCA_API_SECRET_KEY", "ALPACA_SECRET_KEY")
ACCOUNT_ENV = "DESK_PAPER_ACCOUNT"


@dataclass(frozen=True)
class Etf:
    symbol: str
    leverage: int
    side: str
    theme: str


def side_sign(side: str) -> int:
    """+1 for a long/bull fund, -1 for a short/inverse/bear fund (desk.toml uses LONG / SHORT)."""
    s = str(side or "").strip().lower()
    if s in ("long", "bull"):
        return 1
    if s in ("short", "bear", "inverse"):
        return -1
    raise ValueError(f"unknown ETF side {side!r}")


def load(path: Path = CONFIG) -> dict:
    with open(path, "rb") as f:
        cfg = tomllib.load(f)
    cfg["etfs"] = [Etf(e["symbol"], int(e["leverage"]), e["side"], e["theme"]) for e in cfg["etf"]]
    if len({e.symbol for e in cfg["etfs"]}) != len(cfg["etfs"]):
        raise ValueError("duplicate symbol in the universe")
    for e in cfg["etfs"]:
        release_guard.assert_allowed(e.symbol, context="config etf universe")
    for s in cfg.get("macro", {}).get("symbols") or []:
        release_guard.assert_allowed(s, context="config macro.symbols")
    for s in cfg.get("news", {}).get("massive_tickers") or []:
        release_guard.assert_allowed(s, context="config news.massive_tickers")
    for s in cfg.get("news", {}).get("finnhub", {}).get("company_tickers") or []:
        release_guard.assert_allowed(s, context="config news.finnhub.company_tickers")
    for rule in cfg.get("taxonomy") or []:
        for s in rule.get("tickers") or []:
            release_guard.assert_allowed(s, context=f"config taxonomy.{rule.get('theme', '')}")
    # Phase 3 keys: a bad value is logged as an ERROR and the config still loads, so an exit cee5a6b would have run is
    # never stopped by them. At runtime [exit_incidents] falls back to its defaults (exit_incident.load_config, not
    # strict) and a bad new_position_cutoff_minutes refuses every BUY (ibkr.new_position_cutoff_refusal); SELL unaffected.
    try:
        exit_incident.load_config(cfg.get(exit_incident.CONFIG_SECTION, {}), strict=True)
    except ValueError as exc:
        logger.error("config error in [%s] (defaults used at runtime): %s", exit_incident.CONFIG_SECTION, exc)
    # plan update keys ([profitability] max_plan_extension_days / max_plan_updates): a bad value is logged and its default
    # is used at runtime (plan_update.load_limits); the config still loads
    for msg in plan_update.load_limits(cfg.get(plan_update.CONFIG_SECTION))[1]:
        logger.error("config error (default used at runtime): %s", msg)
    try:
        new_position_cutoff_minutes(cfg)
    except ValueError as exc:
        logger.error("config error in [execution] new_position_cutoff_minutes (every BUY is refused; SELL unaffected): %s", exc)
    return cfg


def ensure_dirs() -> None:
    for d in (PRICES, INTRADAY_PRICES, NEWS, DECISIONS, REPORTS, LOGS):
        d.mkdir(parents=True, exist_ok=True)


def load_local_env(path: Path | None = None) -> bool:
    """Load key=value pairs from a local gitignored .env file without overriding os.environ."""
    target = path or ENV_FILE
    if not target.exists():
        return False
    for raw_line in target.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key and not os.environ.get(key):
            os.environ[key] = value
    return True


def ensure_env_template(path: Path | None = None) -> Path:
    """Create a commented local .env template if missing; never overwrite an existing file."""
    target = path or ENV_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    if not target.exists():
        target.write_text(
            "# Local secrets and paper account config (gitignored under data/).\n"
            "# Remove the leading # and fill in values, then restart desk commands.\n"
            "# Explicit PowerShell $env:... variables always take precedence.\n"
            "\n"
            "# DESK_PAPER_ACCOUNT=DU1234567\n"
            "# ANTHROPIC_API_KEY=sk-ant-...\n"
            "# POE_API_KEY=\n"
            "# DEEPSEEK_API_KEY=\n"
            "# QWEN_API_KEY=\n"
            "# DASHSCOPE_API_KEY=\n"
            "# MASSIVE_API_KEY=\n"
            "# FINNHUB_API_KEY=\n"
            "# FRED_API_KEY=\n"
            "# APCA_API_KEY_ID=\n"
            "# APCA_API_SECRET_KEY=\n",
            encoding="utf-8",
        )
    return target


def massive_key() -> str:
    for name in KEY_ENVS:
        v = os.environ.get(name, "")
        if v:
            return v
    return ""


def finnhub_key() -> str:
    for name in FINNHUB_KEY_ENVS:
        v = os.environ.get(name, "").strip()
        if v:
            return v
    return ""


def fred_key() -> str:
    for name in FRED_KEY_ENVS:
        v = os.environ.get(name, "").strip()
        if v:
            return v
    return ""


def alpaca_key() -> str:
    for name in ALPACA_KEY_ENVS:
        v = os.environ.get(name, "").strip()
        if v:
            return v
    return ""


def alpaca_secret() -> str:
    for name in ALPACA_SECRET_ENVS:
        v = os.environ.get(name, "").strip()
        if v:
            return v
    return ""


def alpaca_configured() -> bool:
    return bool(alpaca_key() and alpaca_secret())


def configured_paper_account(cfg: dict | None = None) -> str:
    env_acct = os.environ.get(ACCOUNT_ENV, "").strip()
    if env_acct:
        return env_acct
    if cfg is None:
        cfg = load()
    return str(cfg.get("execution", {}).get("paper_account") or "").strip()


NEW_POSITION_CUTOFF_MINUTES_DEFAULT = 30


def new_position_cutoff_minutes(cfg: dict | None) -> float:
    """[execution] new_position_cutoff_minutes (Phase 3 section E; default 30 when the key is absent). No new BUY in the
    last this-many minutes of a regular session. Raises ValueError for a bool, a non-number, NaN, infinity or a negative
    value: settings.load logs it as an ERROR and still loads, and risk / the submit gate refuse every BUY (fail closed);
    a SELL never reads it."""
    ex = cfg.get("execution") if isinstance(cfg, Mapping) else None
    if ex is None:
        ex = {}
    raw = ex.get("new_position_cutoff_minutes", NEW_POSITION_CUTOFF_MINUTES_DEFAULT) if isinstance(ex, Mapping) else None
    if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(raw) or raw < 0:
        raise ValueError(f"[execution] new_position_cutoff_minutes must be a number >= 0, got {raw!r}")
    return raw


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def parse_utc(val: str | dt.datetime) -> dt.datetime:
    if isinstance(val, dt.datetime):
        return val if val.tzinfo else val.replace(tzinfo=dt.timezone.utc)
    parsed = dt.datetime.fromisoformat(str(val).replace("Z", "+00:00"))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=dt.timezone.utc)


def latest_closed_session(now_utc: dt.datetime) -> dt.date:
    """Last XNYS trading day whose regular session closed at least one hour ago."""
    return calendar.latest_closed_session(now_utc, grace_minutes=60)


def taipei(ts: dt.datetime) -> str:
    return ts.astimezone(TAIPEI).strftime("%Y-%m-%d %H:%M")
