import datetime as dt
import importlib.util
from pathlib import Path
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
_p = Path(__file__).resolve().parent.parent / "scripts" / "paper_auction_order_test.py"
_spec = importlib.util.spec_from_file_location("paper_test", _p)
pt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pt)


def _t(y, m, d, hh, mm):
    return dt.datetime(y, m, d, hh, mm, tzinfo=NY)


def test_open_window_normal_monday():
    assert pt.in_window("open", _t(2026, 11, 16, 9, 20))
    assert not pt.in_window("open", _t(2026, 11, 16, 9, 28))  # after 09:27:30
    assert not pt.in_window("open", _t(2026, 11, 14, 9, 20))  # Saturday


def test_holiday_and_early_close_blocked():
    assert not pt.in_window("open", _t(2026, 11, 26, 9, 20))  # Thanksgiving
    assert not pt.in_window("close", _t(2026, 11, 27, 15, 10))  # day after Thanksgiving, 13:00 close


def test_close_window():
    assert pt.in_window("close", _t(2026, 11, 16, 15, 30))
    assert not pt.in_window("close", _t(2026, 11, 16, 15, 41))


def test_close_early_window():
    assert pt.in_window("close_early", _t(2026, 11, 16, 10, 45))
    assert not pt.in_window("close_early", _t(2026, 11, 16, 9, 34))  # before 09:35
    assert not pt.in_window("close_early", _t(2026, 11, 16, 15, 41))
    assert not pt.in_window("close_early", _t(2026, 11, 27, 10, 45))  # early-close day
    assert not pt.in_window("close", _t(2026, 11, 16, 10, 45))  # normal close window unchanged


def test_only_paper_ports_allowed():
    assert pt.PORT == 4002
    assert set(pt.PAPER_PORTS) == {4002, 7497}
    assert 4001 not in pt.PAPER_PORTS and 7496 not in pt.PAPER_PORTS  # live ports


def test_mask_account_id():
    m = pt.mask("DU1234567")
    assert m.startswith("DU") and m.endswith("67") and "12345" not in m
