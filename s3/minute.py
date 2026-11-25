"""Massive minute-bar loader. Bars use START time (t, ms UTC). Callers choose a time filter;
`pre_open_only=True` keeps only bars starting before 09:30 ET on EVERY day, so no post-open
minute data is loaded at all."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from s3 import guard, paths


def load_massive_minutes(
    mask: frozenset, pre_open_only: bool, files: list[Path] | None = None
) -> pd.DataFrame:
    files = files or sorted((paths.RAW_MINUTE).glob("massive_QQQ_1m_*_p*.json"))
    parts = []
    for f in files:
        res = json.loads(f.read_bytes()).get("results", [])
        if res:
            parts.append(pd.DataFrame(res))
    df = pd.concat(parts, ignore_index=True).rename(columns={"t": "t_ms"})
    df["ts_et"] = pd.to_datetime(df["t_ms"], unit="ms", utc=True).dt.tz_convert("America/New_York")
    df = df.drop_duplicates("t_ms").sort_values("t_ms").reset_index(drop=True)
    mins = df["ts_et"].dt.hour * 60 + df["ts_et"].dt.minute
    if pre_open_only:
        df = df[mins < 570].copy()
    else:
        df = guard.drop_post_open_minutes(df, mask)
    guard.assert_minutes_redacted(df, mask)
    df["date"] = df["ts_et"].dt.tz_localize(None).dt.normalize()
    return df
