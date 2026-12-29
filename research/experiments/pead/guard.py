"""Which rows may be read. Discovery is free, Validation needs the lead's unlock file, the holdout is shut."""

import json
import re
import subprocess
from pathlib import Path

import numpy as np

from pead.settings import DISCOVERY, DISCOVERY_LIMIT, HARD_LIMIT, VALIDATION, Period

REPO = Path(__file__).resolve().parents[3]
# Nasdaq-100 products of 2004-2020. QQQ traded as QQQQ from December 2004 to March 2011.
BANNED = frozenset("QQQ QQQQ QQQM TQQQ SQQQ QLD QID PSQ QQEW QQXT QTEC QYLD".split())


class LockedError(RuntimeError):
    """A period was asked for that may not be opened."""


def open_period(name: str, unlock: Path | None = None, repo: Path = REPO) -> Period:
    """The period to load. Every loader takes the result of this function and nothing else."""
    if name == "discovery":
        return DISCOVERY
    if name == "validation":
        check_unlock(unlock, repo)
        return VALIDATION
    if name == "holdout":
        raise LockedError("the 2021+ stock holdout is closed; this program cannot open it")
    raise ValueError(f"unknown period: {name}")


def check_unlock(unlock: Path | None, repo: Path) -> str:
    """The unlock file is JSON: {"discovery_verdict_commit": "<40 hex>", "discovery_verdict": "PASS"}."""
    if unlock is None or not Path(unlock).is_file():
        raise LockedError("Validation needs the unlock file that the lead writes after the Discovery verdict")
    try:
        content = json.loads(Path(unlock).read_text(encoding="utf-8"))
        commit, verdict = content["discovery_verdict_commit"], content["discovery_verdict"]
    except (ValueError, KeyError, TypeError) as bad:
        raise LockedError(f"unreadable unlock file: {bad!r}") from bad
    if verdict != "PASS":
        raise LockedError("Discovery did not pass: the study has ended and Validation stays shut")
    if not re.fullmatch(r"[0-9a-f]{40}", str(commit)):
        raise LockedError("the unlock file must hold the full 40-digit commit of the Discovery verdict")
    ask = ["git", "-C", str(repo), "merge-base", "--is-ancestor", commit, "HEAD"]
    found = subprocess.run(ask, capture_output=True, check=False)
    if found.returncode != 0:
        raise LockedError(f"commit {commit} is not in the history of this branch")
    return commit


def check_limit(period: Period) -> None:
    """Second lock, inside the loader: a hand-made Period cannot reach further than the two real ones."""
    if period.limit > HARD_LIMIT:
        raise LockedError("no row after 2020-12-31 may be loaded")
    if period.limit > DISCOVERY_LIMIT and period != VALIDATION:
        raise LockedError("rows after 2014-12-31 may be loaded for Validation only")


def check_days(what: str, days: np.ndarray, period: Period) -> None:
    """Third lock: look at what was read."""
    days = np.asarray(days, dtype="datetime64[D]")
    if len(days) and np.nanmax(days) > period.limit:
        raise LockedError(f"{what} holds a row after {period.limit}")
