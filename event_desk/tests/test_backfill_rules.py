import datetime as dt

from event_desk.backfill_rules import find_gap, outage_id_for

UTC = dt.timezone.utc


def test_gap_found_over_threshold():
    a = dt.datetime(2026, 12, 15, 18, 10, 53, tzinfo=UTC)
    b = dt.datetime(2026, 12, 16, 4, 54, 7, tzinfo=UTC)
    assert find_gap(a, b, 10) == (a, b)


def test_short_gaps_ignored_two_long_gaps_two_outages():
    t = dt.datetime(2026, 12, 15, 18, 0, tzinfo=UTC)
    assert find_gap(t, t + dt.timedelta(minutes=9), 10) is None
    g1 = find_gap(t, t + dt.timedelta(minutes=30), 10)
    t2 = t + dt.timedelta(hours=3)
    g2 = find_gap(t2, t2 + dt.timedelta(minutes=30), 10)
    assert g1 and g2
    assert outage_id_for(g1[0]) != outage_id_for(g2[0])
    assert outage_id_for(g1[0]) == "out_20261215T180000Z"


def test_no_heartbeat_returns_none():
    assert find_gap(None, dt.datetime(2026, 12, 16, tzinfo=UTC), 10) is None
