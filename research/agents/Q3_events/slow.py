"""Second derivation without exchange_calendars, pandas time zones or duckdb: holiday, half-day and
daylight-saving rules written out, one event at a time. Used for the hand cases and against all rows."""

from datetime import date, datetime, time, timedelta

DAY = timedelta(days=1)
CLOSED_ONCE = {date(2004, 6, 11), date(2007, 1, 2), date(2012, 10, 29), date(2012, 10, 30), date(2018, 12, 5)}


def nth_weekday(year: int, month: int, weekday: int, nth: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (nth - 1))


def easter(year: int) -> date:
    a, b, c = year % 19, year // 100, year % 100
    d, e = divmod(b, 4)
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month, day = divmod(h + m - 7 * n + 114, 31)
    return date(year, month, day + 1)


def moved(day: date) -> date | None:
    """Sunday holidays go to Monday, Saturday ones to Friday; New Year on a Saturday is not made up."""
    if day.weekday() == 6:
        return day + DAY
    if day.weekday() == 5:
        return None if (day.month, day.day) == (1, 1) else day - DAY
    return day


def holidays(year: int) -> set[date]:
    memorial = nth_weekday(year, 6, 0, 1) - 7 * DAY
    out = {
        moved(date(year, 1, 1)),
        moved(date(year, 7, 4)),
        moved(date(year, 12, 25)),
        easter(year) - 2 * DAY,
    }
    out |= {nth_weekday(year, 1, 0, 3), nth_weekday(year, 2, 0, 3), memorial, nth_weekday(year, 9, 0, 1)}
    out |= {nth_weekday(year, 11, 3, 4)}
    return {d for d in out if d} | CLOSED_ONCE


def is_session(day: date) -> bool:
    return day.weekday() < 5 and day not in holidays(day.year)


def half_day(day: date) -> bool:
    """Day after Thanksgiving, 24 December, 3 July (Monday to Thursday), if the exchange is open.

    3 July 2013 to 2020 and earlier years: early close when 4 July falls on Tuesday to Friday.
    """
    if not is_session(day):
        return False
    if day == nth_weekday(day.year, 11, 3, 4) + DAY:
        return True
    if (day.month, day.day) == (12, 24):
        return True
    return (day.month, day.day) == (7, 3)


def utc_offset(day: date) -> int:
    """Hours New York is behind UTC at noon of the day: rule of 1987-2006 and rule since 2007."""
    y = day.year
    if y >= 2007:
        start, end = nth_weekday(y, 3, 6, 2), nth_weekday(y, 11, 6, 1)
    else:
        start = nth_weekday(y, 4, 6, 1)
        end = max(date(y, 10, d) for d in range(25, 32) if date(y, 10, d).weekday() == 6)
    return 4 if start <= day < end else 5


def moment(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute)) + timedelta(hours=utc_offset(day))


def close_utc(day: date) -> datetime:
    return moment(day, 13 if half_day(day) else 16)


def step(day: date, way: int) -> date:
    """Next session in the direction `way`, the day itself not included."""
    day += way * DAY
    while not is_session(day):
        day += way * DAY
    return day


def new_york(utc: datetime) -> datetime:
    return utc - timedelta(hours=utc_offset((utc - timedelta(hours=5)).date()))


def work_out(utc: datetime, report: date) -> dict[str, object]:
    """b, R, entry and distance for one filing, by readings 2 and 3 of the plan."""
    here = new_york(utc)
    r = here.date() if is_session(here.date()) else step(here.date(), 1)
    while close_utc(r) <= utc:
        r = step(r, 1)
    last = here.date() if is_session(here.date()) else step(here.date(), -1)
    while close_utc(last) >= utc:
        last = step(last, -1)
    distance, day = 0, report + DAY
    while day <= here.date() and distance < 2:
        distance, day = distance + is_session(day), day + DAY
    base = step(report, -1) if distance == 1 else last
    return {"ny": here, "b": base, "r": r, "entry": step(r, 1), "distance": distance}
