"""From filings to signals: dates, eligibility, announcement return, threshold. No filing disappears."""

import numpy as np
import pandas as pd

from pead import adapter
from pead.loaders import Inputs
from pead.market import TICKS, DataError, Floats, Ints, volume_rule
from pead.sessions import Sessions, base_and_reaction, public_day
from pead.settings import FIRST_ITEM_202, ONE_DAY, Settings
from pead.spans import Spans

ELIGIBLE = "eligible"
SIGNAL = "signal"
STALE_REACH = 10  # sessions before R at which the news of a late filing is looked for at the earliest


def make_signals(data: Inputs, rule: Settings) -> pd.DataFrame:
    """One row per filing with b, R, e (session numbers), EAR, threshold, surprise and `status`.

    `status` is 'signal' or the first rule that the filing fails, in the order of the code below. `in_pool`
    marks the events that count for the threshold of the next quarter.

    With `rule.shift` b and R are moved into the past first; everything after that sees the moved dates only.
    """
    ses, panel = data.sessions, data.panel
    ev = data.events.sort_values(["accession", "event_id"], kind="stable").reset_index(drop=True)
    base, reaction, distance = base_and_reaction(
        ses, ev["accepted"].to_numpy(), ev["filed"].to_numpy(), ev["report"].to_numpy()
    )
    mixed = np.zeros(len(ev), bool)
    if rule.shift:
        mixed = touches_truth(ev, ses, base, reaction, rule)
        base, reaction = base - rule.shift, reaction - rule.shift
    sid = ev["sid"].fillna(-1).to_numpy(np.int64)
    sec = panel.locate(sid)
    status = np.full(len(ev), "", object)

    def drop(where: np.ndarray, reason: str) -> None:
        status[(status == "") & where] = reason

    drop(~ev["form"].isin(adapter.FORMS).to_numpy(), "amendment_or_other_form")
    early = public_day(ev["accepted"].to_numpy(), ev["filed"].to_numpy()) < FIRST_ITEM_202
    drop(early, "before_item_2_02")
    items = ev["items"].fillna("").astype(str)
    drop(~items.str.contains("2.02", regex=False).to_numpy(), "no_item_2_02")
    for reason in sorted(adapter.DROPPED):
        drop((ev["dropped"] == reason).to_numpy(bool), reason)
    drop(distance < 0, "no_report_date")
    drop(distance > 1, "stale_filing")
    drop(~ev["category"].isin(adapter.COMMON).to_numpy(), "not_common_stock")
    drop(ev["exchange"].isna().to_numpy(), "not_on_nyse_amex_nasdaq")
    drop(sid < 0, "no_security_found")
    drop(sec < 0, "no_price_rows")
    drop(~first_news(ev, rule.quiet_days), "filing_in_45_days_before")
    drop(mixed, "touches_a_true_event")
    drop(base < 0, "base_before_the_data")
    drop(reaction >= panel.length, "reaction_after_the_period")

    left = np.flatnonzero(status == "")
    s, b, r = sec[left], base[left], reaction[left]
    median, traded = volume_rule(panel, s, b, rule.window)
    ear = _spread_out(len(ev), left, announcement_return(data, s, b, r))
    volume, days = _spread_out(len(ev), left, median), _spread_out(len(ev), left, traded.astype(float))
    close_b = _spread_out(len(ev), left, panel.ticks("close", s, b).astype(float))
    close_r = _spread_out(len(ev), left, panel.ticks("close", s, r).astype(float))
    drop(close_b == 0, "no_close_on_b")
    drop(close_b < round(rule.min_price * TICKS), "price_below_5")
    drop(days < rule.min_traded, "traded_on_too_few_sessions")
    drop(volume < rule.min_dollar_volume, "dollar_volume_below_10m")
    drop(close_r == 0, "no_close_on_R")

    pool = status == ""
    quarter = quarter_number(ses.days, reaction)
    limit = thresholds(quarter, ear, pool, rule)
    now, before = earnings(ev["accession"], data.eps)
    in_period = ses.days[np.maximum(base, 0)] >= data.period.first_base
    drop(~in_period, "base_before_the_period")
    drop(np.isnan(limit), "no_threshold")
    drop(~((ear > limit) & (ear > 0)), "ear_not_above_threshold")
    if rule.earnings != "any":
        check_releases(ev["accession"][status == ""], data.eps)
    readable, up = ~(np.isnan(now) | np.isnan(before)), now > before
    if rule.earnings in ("up", "not_up"):
        drop(~readable, "earnings_unreadable")
    if rule.earnings == "up":
        drop(~up, "earnings_not_up")
    elif rule.earnings == "not_up":
        drop(up, "earnings_up")
    elif rule.earnings == "unreadable":
        drop(readable, "earnings_readable")
    drop(np.ones(len(ev), bool), SIGNAL)
    return ev[["event_id", "cik", "accession", "symbol", "accepted", "filed", "report"]].assign(
        sid=sid,
        sec=sec,
        b=base,
        R=reaction,
        e=reaction + 1 + rule.delay,
        ear=ear,
        dollar_volume=volume,
        quarter=quarter,
        threshold=limit,
        eps=now,
        eps_year_ago=before,
        in_pool=pool,
        status=status,
    )


def _spread_out(length: int, where: Ints, values: Floats) -> Floats:
    out = np.full(length, np.nan)
    out[where] = values
    return out


def touches_truth(ev: pd.DataFrame, ses: Sessions, base: Ints, reaction: Ints, rule: Settings) -> np.ndarray:
    """True if a moved event, from its b to its exit, shares time with b to exit of any true filing.

    All Item 2.02 filings of the company count, its own and dropped ones too. The news of a filing that came
    late was out before the report date, so its stretch starts there, at most STALE_REACH sessions before R.
    """
    out_before = np.maximum(ses.last_before(ev["report"].to_numpy()), reaction - STALE_REACH)
    after = 1 + rule.delay + rule.hold
    true = Spans.of(ev["cik"], np.minimum(base, out_before), reaction + after)
    return true.touched(ev["cik"], base - rule.shift, reaction - rule.shift + after)


def first_news(ev: pd.DataFrame, quiet_days: int) -> np.ndarray:
    """False if the company had any Item 2.02 filing up to `quiet_days` calendar days before (reading 4).

    Days are counted in New York, by acceptance, by filing date if the time is missing. Such a filing comes
    after all others of its day. Filings of the same moment are ordered by accession number.
    """
    day = public_day(ev["accepted"].to_numpy(), ev["filed"].to_numpy())
    end_of_day = (day + ONE_DAY).astype("datetime64[ns]") + np.timedelta64(5, "h")
    moment = np.where(ev["accepted"].isna(), end_of_day, ev["accepted"].to_numpy().astype("datetime64[ns]"))
    frame = pd.DataFrame({"cik": ev["cik"], "moment": moment, "accession": ev["accession"], "day": day})
    frame = frame.sort_values(["cik", "moment", "accession"], kind="stable")
    gap = frame.groupby("cik")["day"].diff().dt.days
    return (~(gap <= quiet_days)).reindex(ev.index).to_numpy(bool)


def announcement_return(data: Inputs, sec: Ints, base: Ints, reaction: Ints) -> Floats:
    """close(R) / close(b) - 1 without splits, minus the same for SPY."""
    panel, spy = data.panel, np.full(len(sec), data.panel.spy)
    stock = panel.comparable("close", sec, reaction) / panel.comparable("close", sec, base)
    market = panel.comparable("close", spy, reaction) / panel.comparable("close", spy, base)
    return (stock - 1) - (market - 1)


def quarter_number(days: np.ndarray, session: Ints) -> Ints:
    """Calendar quarter of a session, counted from 1970."""
    month = days[np.minimum(session, len(days) - 1)].astype("datetime64[M]").astype(np.int64)
    return month // 3


def quarter_levels(quarter: Ints, ear: Floats, pool: np.ndarray, rule: Settings) -> dict[int, float]:
    """Threshold by the quarter in which it applies: a percentile of the EARs of the quarter before."""
    level = {}
    for q in np.unique(quarter[pool]):
        values = ear[pool & (quarter == q)]
        if len(values) >= rule.min_pool:
            level[int(q) + 1] = float(np.quantile(values, rule.percentile, method="linear"))
    return level


def thresholds(quarter: Ints, ear: Floats, pool: np.ndarray, rule: Settings) -> Floats:
    """The threshold of each event, NaN if the quarter before had too few."""
    level = quarter_levels(quarter, ear, pool, rule)
    return np.array([level.get(int(q), np.nan) for q in quarter])


def check_releases(accession: pd.Series, eps: pd.DataFrame) -> None:
    """Reading 26: a filing above the threshold whose press release was never read stops the program."""
    never = accession[~accession.isin(eps["accession"])]
    if len(never):
        raise DataError(f"{len(never)} filings above the threshold were never read: {' '.join(never)}")


def earnings(accession: pd.Series, eps: pd.DataFrame) -> tuple[Floats, Floats]:
    """EPS now and a year ago, NaN unless the parser read both from a table (reading 1)."""
    table = eps.set_index("accession").reindex(accession)
    ok = table["method"].astype("str").str.startswith(adapter.READABLE_EPS).to_numpy(bool)
    now, before = table["eps"].to_numpy(float), table["eps_year_ago"].to_numpy(float)
    ok = ok & ~(np.isnan(now) | np.isnan(before))
    return np.where(ok, now, np.nan), np.where(ok, before, np.nan)
