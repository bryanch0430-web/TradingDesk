"""Daily prices in memory: rows sorted by security and session, with two index tables to find them."""

from dataclasses import dataclass

import numpy as np
import pandas as pd
from numpy.typing import ArrayLike, NDArray

from pead import adapter
from pead.sessions import Sessions
from pead.settings import ONE_DAY

Floats = NDArray[np.float64]
Ints = NDArray[np.int64]
TICKS = 10_000  # prices are whole hundredths of a cent (reading 16)
NEVER = np.iinfo(np.int32).max
# Part of the last price that is left: Shumway (1997), Shumway and Warther (1999)
LEFT_AFTER_REMOVAL = {"NYSE": 0.70, "AMEX": 0.70, "NASDAQ": 0.45}


class DataError(ValueError):
    """The input breaks its own description. Nothing is repaired here."""


@dataclass(frozen=True, eq=False)
class Panel:
    sids: Ints  # sorted, one per security; everything else uses its position in this list
    spy: int
    session: NDArray[np.int32]  # per row
    open: Ints  # per row, in ticks, 0 = no usable price
    close: Ints
    dv: Floats
    adj: Floats
    row: NDArray[np.int32]  # [security, session] -> row, -1 = no trade
    last: NDArray[np.int32]  # [security, session] -> row of the last close up to and including the session

    @property
    def length(self) -> int:
        """Number of sessions with loaded data."""
        return self.row.shape[1]

    def locate(self, sids: ArrayLike) -> Ints:
        """Position of each sid, -1 if it has no row."""
        sids = np.asarray(sids, np.int64)
        at = np.minimum(np.searchsorted(self.sids, sids), len(self.sids) - 1)
        return np.where(self.sids[at] == sids, at, -1)

    def ticks(self, field: str, sec: ArrayLike, ses: ArrayLike) -> Ints:
        """Real price of exactly this session in ticks, 0 if there is none."""
        row = self.row[sec, ses]
        return np.where(row >= 0, getattr(self, field)[row], 0)

    def factor(self, sec: ArrayLike, ses: ArrayLike) -> Floats:
        """Split factor of a session with a trade."""
        return self.adj[self.row[sec, ses]]

    def comparable(self, field: str, sec: ArrayLike, ses: ArrayLike) -> Floats:
        """Split-free price of exactly this session, not a number if there is none."""
        row = self.row[sec, ses]
        price = np.where(row >= 0, getattr(self, field)[row], 0)
        return np.where(price > 0, price / TICKS * self.adj[row], np.nan)

    def mark(self, sec: ArrayLike, ses: ArrayLike) -> Floats:
        """Split-free last close up to and including this session."""
        row = self.last[sec, ses]
        return np.where(row >= 0, self.close[row] / TICKS * self.adj[row], np.nan)


def build_panel(bars: pd.DataFrame, ses: Sessions, limit: np.datetime64) -> Panel:
    """`bars` has sid, symbol, d, open, close, dv, adj in any order. Missing prices are NaN."""
    length = int(ses.first_after(limit))
    days = bars["d"].to_numpy().astype("datetime64[D]")
    number = np.searchsorted(ses.days, days)
    if len(bars) == 0 or number.max() >= length or (ses.days[number] != days).any():
        raise DataError("bars are empty, after the limit or not on a NYSE session")
    sids, sec = np.unique(bars["sid"].to_numpy(np.int64), return_inverse=True)
    spy = np.unique(sec[(bars["symbol"] == adapter.SPY).to_numpy(bool)])
    if len(spy) != 1:
        raise DataError(f"SPY must be exactly one sid, found {len(spy)}")
    key = sec * length + number
    order = np.argsort(key, kind="stable")
    key = key[order]
    if (key[1:] == key[:-1]).any():
        raise DataError("two rows for one sid on one day")
    adj, dv = bars["adj"].to_numpy(float)[order], bars["dv"].to_numpy(float)[order]
    if not (np.isfinite(adj) & (adj > 0)).all() or not (dv >= 0).all():
        raise DataError("adj must be above zero and dv not negative on every row")
    open_, close = (_to_ticks(bars[name].to_numpy(float)[order]) for name in ("open", "close"))
    row = np.full(len(sids) * length, -1, np.int32)
    row[key] = np.arange(len(key), dtype=np.int32)
    last = row.copy()
    last[key[close == 0]] = -1
    row, last = row.reshape(-1, length), last.reshape(-1, length)
    np.maximum.accumulate(last, axis=1, out=last)
    return Panel(sids, int(spy[0]), number[order].astype(np.int32), open_, close, dv, adj, row, last)


def _to_ticks(price: Floats) -> Ints:
    known = ~np.isnan(price)
    if not (price[known] > 0).all():
        raise DataError("prices must be above zero")
    return np.rint(np.where(known, price, 0.0) * TICKS).astype(np.int64)


def volume_rule(panel: Panel, sec: Ints, ses: Ints, window: int) -> tuple[Floats, Ints]:
    """Median dollar volume of the `window` sessions that end at `ses`, and on how many of them it traded.

    A session without a trade, or before the first loaded one, counts as zero volume and is not traded
    (reading 6); a loaded session with zero dollars traded is not traded either (D1).
    """
    median, traded = np.empty(len(sec)), np.empty(len(sec), np.int64)
    back = np.arange(-window + 1, 1)
    for part in np.array_split(np.arange(len(sec)), max(1, len(sec) // 50_000)):
        when = ses[part, None] + back
        row = np.where(when >= 0, panel.row[sec[part, None], np.maximum(when, 0)], -1)
        dollars = np.where(row >= 0, panel.dv[row], 0.0)
        median[part] = np.median(dollars, axis=1)
        traded[part] = (dollars > 0).sum(axis=1)
    return median, traded


@dataclass(frozen=True, eq=False)
class Endings:
    """Per security: session at whose open the delisting is booked (NEVER if none), part left, reason."""

    session: Ints
    left: Floats
    reason: NDArray[np.object_]
    counts: dict[str, int]


def endings(
    panel: Panel, ses: Sessions, delist: pd.DataFrame, securities: pd.DataFrame, unknown_loss: bool
) -> Endings:
    """Delistings come from the table alone. A series that stops without a row there is held and counted."""
    n = len(panel.sids)
    when, left, reason = np.full(n, NEVER, np.int64), np.ones(n), np.full(n, "", object)
    traded = panel.session[panel.row.max(axis=1)]  # rows of a security are in the order of time
    table = delist.assign(sec=panel.locate(delist["sid"])).query("sec >= 0")
    if table["sec"].duplicated().any():
        raise DataError("two delistings for one sid")
    later = 0
    for _sid, sec, day, why, exchange in table[["sid", "sec", "last_day", "reason", "exchange"]].itertuples(
        index=False
    ):
        if why not in adapter.REASONS:
            raise DataError(f"unknown delisting reason {why!r}")
        listed = int(ses.last_before(np.datetime64(day, "D") + ONE_DAY))
        later += traded[sec] > listed
        when[sec] = max(listed, traded[sec]) + 1
        reason[sec] = adapter.REASONS[why]
        if reason[sec] in ("bankruptcy", "cause") or (reason[sec] == "unknown" and unknown_loss):
            # an exchange that is neither NYSE nor AMEX, including an empty one, takes the larger loss (D2)
            left[sec] = LEFT_AFTER_REMOVAL.get(
                exchange if isinstance(exchange, str) else "NASDAQ", LEFT_AFTER_REMOVAL["NASDAQ"]
            )
    quiet = (when == NEVER) & (traded < panel.length - 1)
    counts = {
        "delisted": int((when != NEVER).sum()),
        "bars_after_last_day": int(later),
        "stopped_without_a_row": int(quiet.sum()),
        "of_these_silent_for_over_20_sessions": int((quiet & (traded < panel.length - 21)).sum()),
    }
    return Endings(when, left, reason, counts)
