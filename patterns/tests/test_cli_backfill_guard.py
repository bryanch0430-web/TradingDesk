"""backfill refuses days that have not closed yet, before any request is made."""

from __future__ import annotations

import datetime as dt

import pytest

from patterns_core import cli

# 2026-11-26 18:35 UTC: Thanksgiving afternoon in New York; the latest closed session is 2026-11-25.
THANKSGIVING = dt.datetime(2026, 11, 26, 18, 35, tzinfo=dt.UTC)
# 2026-11-28 04:00 UTC: Friday 2026-11-27 (half day, closed 13:00 New York) is closed.
SATURDAY = dt.datetime(2026, 11, 28, 4, 0, tzinfo=dt.UTC)


def _no_client():
    pytest.fail("no client may be created and no request sent")


@pytest.mark.parametrize("dry", [False, True])
def test_a_day_that_has_not_closed_is_refused_without_any_request(capsys, dry):
    argv = ["backfill", "--from", "2026-11-27", "--to", "2026-11-27"] + (["--dry-run"] if dry else [])
    assert cli.main(argv, client_factory=_no_client, now=lambda: THANKSGIVING) == 2
    out = capsys.readouterr().out
    assert "2026-11-27 has not closed yet" in out and "2026-11-25" in out and "nothing was requested" in out


def test_the_same_day_is_accepted_once_it_has_closed(capsys):
    argv = ["backfill", "--from", "2026-11-27", "--to", "2026-11-27", "--dry-run"]
    assert cli.main(argv, client_factory=_no_client, now=lambda: SATURDAY) == 0
    out = capsys.readouterr().out
    assert "grouped_requests: 1" in out and "first/last day to fetch: 2026-11-27 / 2026-11-27" in out


def test_from_after_to_is_refused(capsys):
    argv = ["backfill", "--from", "2026-11-25", "--to", "2026-11-24", "--dry-run"]
    assert cli.main(argv, client_factory=_no_client, now=lambda: SATURDAY) == 2
    assert "is after --to" in capsys.readouterr().out


def test_the_latest_closed_session_rolls_over_at_the_close():
    assert cli.latest_closed(THANKSGIVING) == dt.date(2026, 11, 25)
    assert cli.latest_closed(dt.datetime(2026, 11, 27, 17, 59, tzinfo=dt.UTC)) == dt.date(2026, 11, 25)
    # exactly at the close (13:00 New York) the day is not closed yet; one minute later it is
    assert cli.latest_closed(dt.datetime(2026, 11, 27, 18, 0, tzinfo=dt.UTC)) == dt.date(2026, 11, 25)
    assert cli.latest_closed(dt.datetime(2026, 11, 27, 18, 1, tzinfo=dt.UTC)) == dt.date(2026, 11, 27)
