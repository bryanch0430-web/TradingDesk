"""Whole runs on made-up files: planted edge, zero edge, cutting off the future, the comparison tool."""
import pathlib
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

import compare
from replica import bench, fake
from replica.adapter import Loaded, load
from replica.bars import STEP, Bars
from replica.config import MAIN, Period
from replica.events import build_events
from replica.study import _dated, daily, measure, study
from replica.trades import run

THREE = Period('discovery', np.datetime64('2005-01-03'), np.datetime64('2007-12-31'), 2.0)


def make(folder: pathlib.Path, seed: int, drift: float, stocks: int = 420) -> Loaded:
    fake.write(folder, fake.Plan(stocks=stocks, first=2004, last=2007, drift=drift, seed=seed))
    return load(folder, 2004, THREE.last_exit)


def main_run(x: Loaded, mult: float = 1.0) -> dict:
    m = x.market
    events, _ = build_events(x.filings, x.eps, m)
    r = run(m, events, replace(MAIN, cost_mult=mult), THREE)
    u = bench.universe(m, m.sess.first_on_or_after(THREE.first_base) - 25, m.end)
    ew = bench.equal_weight(m, u, m.end)
    return measure(m, r, daily(m, r, bench.spy(m), ew), 0)


@pytest.fixture(scope='module')
def planted(tmp_path_factory: pytest.TempPathFactory) -> Loaded:
    return make(tmp_path_factory.mktemp('planted'), 11, 0.04)


def test_planted_edge_is_found_and_the_whole_study_runs(planted: Loaded) -> None:
    x = planted
    r = study(x, THREE, draws=300, small=50)
    s = r['summary']
    assert s['gate']['PASS']
    assert s['main']['alpha_ew']['t'] > 3
    assert 2.0 < s['main']['gross_pct_per_trade'] < 6.5
    low, high = s['main']['bootstrap_95']['net_pct_per_trade']
    assert low < s['main']['net_pct_per_trade']['mean'] < high
    t = s['tests']
    assert t['4 random control']['p one-sided'] < 0.05
    assert t['7 fake dates, jump only']['alpha_ew']['t'] < 2                # no gain where none was planted
    assert t['2 costs']['cost_2x']['cost_usd'] == pytest.approx(2 * s['main']['cost_usd'])
    assert t['2 costs']['cost_2x']['net_usd'] < s['main']['net_usd']
    assert t['2 costs']['spread_second']['net_usd'] == s['main']['net_usd']     # no effect before 2018
    assert 'were never read' in t['7 fake dates, with the later earnings figure (looks ahead)']['left out']
    assert t['9 SPY with dividends after tax']['alpha_day'] < s['main']['alpha_spy']['alpha_day']
    assert .8 < t['8 factors times the share of the capital invested']['market']['coef'] < 1.2
    assert s['small accounts'][2]['trades'] < s['small accounts'][10]['trades'] < s['main']['trades']
    soft = t['delisted without a known reason: no loss']                    # section 12a, reading 10
    assert soft['trades'] == s['main']['trades']
    assert soft['net_usd'] >= s['main']['net_usd']
    assert soft['alpha_ew']['t'] != s['main']['alpha_ew']['t']               # the basket changes in any case
    per_trade = s['main']['net_usd'] / s['main']['trades'] / 12.80
    assert s['main']['net_pct_of_position_size_per_trade'] == pytest.approx(per_trade)
    jump = r['tables']['jumps'][0]
    news = _dated(x, x.market)
    for c, day in zip(jump.cik, x.market.sess.exact(jump.R_date.to_numpy()), strict=True):
        assert (news.R[(news.cik == c) & (news.R >= 0)] - day).abs().min() > 10
    trades, days = r['tables']['main']
    assert trades.net.sum() == pytest.approx(days.pnl.sum())
    assert (trades.entry_date > trades.R_date).all()
    assert (trades.R_date > trades.b_date).all()


def test_zero_edge_is_not_found(tmp_path: pathlib.Path) -> None:
    """24 markets without an edge. Before costs t is noise around zero; after costs a gate opens by luck only.
    (72 markets, run once by hand: before costs mean 0.10, deviation 1.18; after costs t >= 2 in 2 of 72.)"""
    before, after = [], []
    for seed in range(24):
        x = make(tmp_path / str(seed), 100 + seed, 0.0)
        before.append(main_run(x, 0.0)['alpha_ew']['t'])
        after.append(main_run(x)['alpha_ew']['t'])
    assert abs(np.mean(before)) < 3 * 1.2 / 24**0.5
    assert np.sum(np.abs(before) > 2) <= 5
    assert np.std(before) < 1.8
    assert np.mean(after) < np.mean(before)
    assert np.sum(np.array(after) >= 2) <= 3


@pytest.mark.parametrize('day', ['2005-11-15', '2006-06-30', '2007-02-01'])
def test_the_future_cannot_change_past_signals(planted: Loaded, day: str) -> None:
    """Prices after a session T are deleted, or replaced by nonsense, and filings accepted after its close are
    removed: every signal with R <= T, and every trade closed by then, stays the same to the last bit."""
    x = planted
    unread = x.filings.accession[~x.filings.accession.isin(x.eps.accession)].unique()
    x = replace(x, eps=pd.concat([x.eps, pd.DataFrame({'accession': unread})], ignore_index=True))
    m = x.market
    cut = int(m.sess.last_on_or_before(np.datetime64(day)))
    b, t = m.bars, m.bars.key % STEP
    rng = np.random.default_rng(0)
    n1, n2, n3, n4 = (np.where(t > cut, np.exp(rng.normal(0, 1, len(t))), 1.0) for _ in range(4))
    keep = t <= cut
    sid = b.key // STEP
    short = Bars.build(sid[keep], t[keep], b.open[keep], b.close[keep], b.adj[keep], b.dv[keep])
    wild = Bars.build(sid, t, b.open * n1, b.close * n2, b.adj * n3, b.dv * n4)
    assert (wild.close[keep] == b.close[keep])[np.isfinite(b.close[keep])].all()
    past = x.filings[np.where(x.filings.known, x.filings.acc_ns < m.sess.close_ns[cut],
                              x.filings.filing_day.to_numpy().astype('M8[D]') < m.sess.day[cut])]
    full, _ = build_events(x.filings, x.eps, m)
    a = run(m, full, MAIN, THREE).trades
    end = Period('discovery', THREE.first_base, m.sess.day[cut], 2.0)
    for bars, last, filings in ((short, cut, past), (wild, m.end, x.filings)):
        other = replace(m, bars=bars, end=last)
        got, _ = build_events(filings, x.eps, other)
        pd.testing.assert_frame_equal(full[full.R <= cut].reset_index(drop=True),
                                      got[got.R <= cut].reset_index(drop=True))
        c = run(other, got, MAIN, end if last == cut else THREE).trades
        for one, two in ((a, c), (c, a)):
            done = one[one.exit_date <= m.sess.day[cut]].reset_index(drop=True)
            same = two[two.accession.isin(done.accession)].reset_index(drop=True)
            pd.testing.assert_frame_equal(done, same)
        assert len(done) > 20


def test_compare_finds_every_change(planted: Loaded, tmp_path: pathlib.Path,
                                    capsys: pytest.CaptureFixture[str]) -> None:
    x = planted
    r = study(x, THREE, draws=0, extra=False)['tables']['main']
    files = [tmp_path / n for n in ('ta.csv', 'tb.csv', 'da.csv', 'db.parquet')]

    def write(t: pd.DataFrame, d: pd.DataFrame) -> list[str]:
        r[0].to_csv(files[0], index=False)
        t.to_csv(files[1], index=False)
        r[1].to_csv(files[2], index=False)
        d.to_parquet(files[3])
        return [str(f) for f in files]

    assert compare.main(write(*r)) == 0
    assert '0 differences' in capsys.readouterr().out

    t, d = r[0].copy(), r[1].copy()
    t = t.drop(index=5)                                                     # one trade missing
    t.loc[7, 'net'] += 0.5
    t.loc[8, 'exit_date'] = t.loc[8, 'exit_date'] + pd.Timedelta(days=1)
    d.loc[3, 'E'] += 0.001
    t, d = t.rename(columns={'net': 'net_pnl'}), d.rename(columns={'E': 'exposure'})
    out = tmp_path / 'differences.csv'
    compare.main([*write(t, d), '--out', str(out)])
    got = pd.read_csv(out)
    assert sorted(zip(got['where'], got.field, strict=True)) == [
        ('day', 'E'), ('trade', 'exit_date'), ('trade', 'net'), ('trade only in A', 'net')]
    size = got.loc[got.field.eq('net') & got['where'].eq('trade'), 'size']
    assert float(size.iloc[0]) == pytest.approx(0.5)
    assert got.loc[got.field == 'exit_date', 'size'].iloc[0] == '1 days'

    with pytest.raises(SystemExit, match=r"tb\.csv: no column for \['net'\]"):
        compare.main(write(r[0].drop(columns='net'), r[1]))

    t = r[0].copy()
    t.loc[t.index[: len(t) // 20], 'shares'] += 1                           # 5% with another share count
    t['net'] *= 1.02
    d = r[1].assign(y=r[1].y + 2e-5)
    capsys.readouterr()
    assert compare.main(write(t, d)) == 1
    text = capsys.readouterr().out
    verdict = [line.split()[-1] for line in text.splitlines()[-5:]]
    assert verdict == ['False', 'True', 'False', 'False', 'False']
