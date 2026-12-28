"""The development price loader must never let a 2021+ bar, event or live quote through."""
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'datasets'))
import fetch_dev as f  # noqa: E402


def payload(ts):
    n = len(ts)
    q = {k: [float(i + 1) for i in range(n)] for k in f.BARS}
    return {'chart': {'result': [{
        'meta': {'symbol': 'X', 'gmtoffset': -18000, 'regularMarketPrice': 999.0, 'fiftyTwoWeekHigh': 999.0},
        'timestamp': ts,
        'indicators': {'quote': [q], 'adjclose': [{'adjclose': [1.0] * n}]},
        'events': {'dividends': {'a': {'date': ts[0], 'amount': 1}, 'b': {'date': f.CUT, 'amount': 2}}},
    }]}}


def test_cut_and_strip():
    out, dropped = f.strip(payload([f.CUT - 86400, f.CUT - 1, f.CUT, f.CUT + 86400]))
    r = out['chart']['result'][0]
    assert dropped == 2 and r['timestamp'] == [f.CUT - 86400, f.CUT - 1]
    assert all(len(v) == 2 for v in r['indicators']['quote'][0].values())
    assert 'regularMarketPrice' not in r['meta'] and 'fiftyTwoWeekHigh' not in r['meta']
    assert 'adjclose' not in r['indicators'] and list(r['events']['dividends']) == ['a']


def test_banned():
    assert {'QQQ', 'TQQQ', 'SQQQ'} <= f.BAN
