"""One period from start to end: main rule, neighbours, gates and the tests of section 9."""
from dataclasses import replace

import numpy as np
import pandas as pd

from . import bench, stats
from .adapter import Loaded
from .bars import STEP
from .config import (
    BLOCK,
    CONTROL_DRAWS,
    DRAWS,
    HKD,
    LAGS,
    MAIN,
    MAIN_LAG,
    MIN_CLOSE,
    MIN_DOLLAR_VOLUME,
    MIN_TRADED,
    NEIGHBOURS,
    SEED,
    UNLIMITED_SLOTS,
    Period,
    Setting,
)
from .events import NotReadError, above, build_events, date_events, linear_quantile, thresholds
from .market import Market
from .trades import (
    BOUGHT,
    HELD,
    LEFT,
    Fills,
    Run,
    allocate,
    book,
    candidates,
    fill,
    in_period,
    run,
    settle,
    whole_shares,
)


def exposure(r: Run, b: bench.Bench, n: int) -> np.ndarray:
    """X times capital: what the same dollars earned in the benchmark over the same hours."""
    out = np.zeros(n)
    for hours, back in ((BOUGHT, b.oc), (HELD, b.cc), (LEFT, b.co)):
        k = r.ledger.hours == hours
        out += np.bincount(r.ledger.t[k], r.ledger.value[k] * back[r.ledger.t[k]], n)
    return out


def daily(m: Market, r: Run, spy: bench.Bench, ew: bench.Bench) -> pd.DataFrame:
    """Every session from the first entry to the last exit."""
    n, led, cap = m.end + 1, r.ledger, r.setting.capital
    if not len(r.trades):
        raise ValueError('no trades in this period')
    a, z = int(led.t.min()), int(led.t.max())
    kept = (led.hours == HELD) | (led.hours == LEFT)
    left = m.sess.exact(r.trades.exit_date.to_numpy())
    d = pd.DataFrame({
        'date': m.sess.day[:n], 'pnl': np.bincount(led.t, led.pnl, n),
        'E': np.bincount(led.t[kept], led.value[kept], n) / cap,
        'X_spy': exposure(r, spy, n) / cap, 'X_ew': exposure(r, ew, n) / cap, 'rf': m.rf[:n],
        'positions': np.bincount(led.t, minlength=n) - np.bincount(left, minlength=n)})     # at the close
    d.insert(2, 'y', d.pnl / cap)
    d = d.iloc[a:z + 1].reset_index(drop=True)
    if not np.isfinite(d.drop(columns='date').to_numpy(float)).all():
        raise ValueError('a benchmark or interest value is missing inside the period')
    return d


def regress(d: pd.DataFrame, x: str = 'X_spy', y: str = 'y') -> dict[str, float]:
    left = (d[y] - d.E * d.rf).to_numpy()
    right = (d[x] - d.E * d.rf).to_numpy()
    out: dict[str, float] = {}
    for lag in LAGS:
        f = stats.newey_west(left, right, lag)
        out[f't_lag{lag}'] = float(f.t[0])
        if lag == MAIN_LAG:
            out |= {'alpha_day': float(f.coef[0]), 'alpha_year_pct': float(f.coef[0] * 25200),
                    'beta': float(f.coef[1]), 't': float(f.t[0])}
    return out


def measure(m: Market, r: Run, d: pd.DataFrame, draws: int = DRAWS) -> dict[str, object]:
    t = r.trades
    excess = (d.y - d.E * d.rf).to_numpy()
    month = m.sess.month
    entry = m.sess.exact(t.entry_date.to_numpy())
    of_size = 100 * t.net / r.setting.position                  # reading 12: the 0.40% gate uses this one
    by_day = np.zeros((len(d), 3))
    first = m.sess.exact(d.date.to_numpy()[:1])[0]
    np.add.at(by_day, entry - first, np.column_stack([t.net_pct, of_size, np.ones(len(t))]))
    out: dict[str, object] = {
        'setting': r.setting.__dict__, 'trades': len(t), 'skipped': r.skipped,
        'exit_kinds': t.exit_kind.value_counts().to_dict(), 'gross_usd': float(t.gross.sum()),
        'cost_usd': float(t.cost.sum()), 'net_usd': float(t.net.sum()), 'net_hkd': float(t.net.sum() * HKD),
        'net_usd_per_trade': float(t.net.mean()),
        'net_pct_of_position_size_per_trade': float(of_size.mean()),
        'cost_pct_per_trade': float((100 * t.cost / t.invested).mean()),
        'gross_pct_per_trade': float((100 * t.gross / t.invested).mean()),
        'net_pct_per_trade': stats.clustered_mean(t.net_pct.to_numpy(), month[entry]),
        'invested_mean': float(d.E.mean()), 'positions_max': int(d.positions.max()),
        'sharpe': stats.sharpe(excess), 'profit_factor': stats.profit_factor(
            d.pnl.to_numpy(), d.date.to_numpy().astype('datetime64[M]').astype(np.int64)),
        'drawdown': stats.drawdown(d.pnl.to_numpy(), r.setting.capital),
        'alpha_spy': regress(d, 'X_spy'), 'alpha_ew': regress(d, 'X_ew')}
    if draws:
        y = excess
        ci: dict[str, list[float]] = {'sharpe': stats.interval(stats.sharpe_draws(y, BLOCK, draws, SEED))}
        for x in ('X_spy', 'X_ew'):
            a = stats.alpha_draws(y, (d[x] - d.E * d.rf).to_numpy(), BLOCK, draws, SEED)
            ci['alpha_year_pct_' + x[2:]] = stats.interval(a * 25200)
        s = stats.block_sums(by_day, BLOCK, draws, SEED)
        with np.errstate(invalid='ignore', divide='ignore'):
            ci['net_pct_per_trade'] = stats.interval(s[:, 0] / s[:, 2])
            ci['net_pct_of_position_size_per_trade'] = stats.interval(s[:, 1] / s[:, 2])
        out['bootstrap_95'] = ci
    return out


def gate(p: Period, main: dict, neighbours: dict[str, dict]) -> dict[str, bool]:
    g = {'net profit > 0': main['net_usd'] > 0,
         f'alpha t >= {p.min_t} against SPY': main['alpha_spy']['t'] >= p.min_t,
         f'alpha t >= {p.min_t} against EW': main['alpha_ew']['t'] >= p.min_t}
    if p.name == 'validation':
        g['Sharpe >= 0.60'] = main['sharpe'] >= 0.60
        g['3 of 4 neighbours with positive alpha against EW'] = \
            sum(v['alpha_ew']['alpha_day'] > 0 for v in neighbours.values()) >= 3
    return g | {'PASS': all(g.values())}


def small_accounts(m: Market, events: pd.DataFrame, p: Period, slots: int,
                   draws: int = CONTROL_DRAWS) -> dict[str, object]:
    """The same signals with few slots, filled at random. Also the fixed order (highest EAR first)."""
    s = replace(MAIN, name=f'slots{slots}', slots=slots, capital=slots * MAIN.position)
    sig, f, _ = candidates(m, events, s, p)
    every = book(m, sig, f, s, {})
    rng, cik = np.random.default_rng(SEED), sig.cik.to_numpy()
    led, a = every.ledger, int(f.e.min())
    days, n = led.t - a, int(f.x.max()) - a + 1
    net, down, count = np.zeros(draws), np.zeros(draws), np.zeros(draws)
    for i in range(draws):
        take = allocate(f.e, f.x, rng.random(len(sig)), cik, slots)
        pnl = np.bincount(days, led.pnl * take[led.trade], n)
        net[i], down[i], count[i] = pnl.sum(), stats.drawdown(pnl, s.capital), take.sum()
    fixed = run(m, events, s, p)
    pnl = np.bincount(fixed.ledger.t - fixed.ledger.t.min(), fixed.ledger.pnl)
    q = (5, 25, 50, 75, 95)
    return {'net_usd': dict(zip(q, np.percentile(net, q).tolist(), strict=True)),
            'drawdown': dict(zip(q, np.percentile(down, q).tolist(), strict=True)),
            'trades': float(np.median(count)), 'share of fillings with a profit': float(np.mean(net > 0)),
            'highest EAR first': {'net_usd': float(fixed.trades.net.sum()), 'trades': len(fixed.trades),
                                  'drawdown': stats.drawdown(pnl, s.capital)}}


def random_control(m: Market, u: bench.Universe, filings: pd.DataFrame, r: Run, last: int,
                   draws: int = CONTROL_DRAWS) -> dict[str, object]:
    """For each trade another stock of the basket, same volume third, same dates, without an Item 2.02
    filing whose reaction session is one of the 20 sessions before entry, or one on the entry session that
    was already public before the open (unknown acceptance time counts as public)."""
    t, s = r.trades, r.setting
    e = m.sess.exact(t.entry_date.to_numpy())
    news = filings[filings.R >= 0]
    r_news = news.R.to_numpy(np.int64)
    base = news.cik.to_numpy() * STEP
    news_key = np.sort(base + r_news)
    known = news.known.to_numpy(bool)
    acc = news.acc_ns.to_numpy(np.int64)
    public = (~known) | (acc < m.sess.open_ns[r_news])
    open_key = np.sort((base + r_news)[public])
    rng = np.random.default_rng(SEED)
    total, used, pool = np.zeros(draws), 0, []
    month = np.searchsorted(u.ends, e, 'left') - 1
    code = {v: i for i, v in enumerate(m.sids)}
    own = t.sid.map(code).to_numpy()
    for i in range(len(t)):
        if month[i] < 0:
            continue
        s0, dv = u.members[month[i]], u.dv[month[i]]
        cut = [linear_quantile(dv, 1 / 3), linear_quantile(dv, 2 / 3)] if len(dv) else [0, 0]
        third = np.searchsorted(cut, dv, 'right') == np.searchsorted(cut, t.dv60[i], 'right')
        c = s0[third & (s0 != own[i]) & (m.cik[s0] != t.cik[i])]
        k = m.cik[c] * STEP + e[i]
        early = np.searchsorted(news_key, k - 1, 'right') == np.searchsorted(news_key, k - 20, 'left')
        same_open = np.searchsorted(open_key, k, 'left') == np.searchsorted(open_key, k, 'right')
        c = c[early & same_open]
        f = fill(m, c, np.full(len(c), e[i]), s.hold, last, s.at_close)
        dvc = dv[np.searchsorted(s0, c)]
        ok = f.ok & (whole_shares(s.position, f.p_in) >= 1)
        if not ok.any():
            continue
        x = settle(m, f.pick(ok), dvc[ok], s)
        net = 100 * x['net'] / x['invested']
        pool.append(len(net))
        used += 1
        total += net[rng.integers(0, len(net), draws)]
    mean = total / max(used, 1)
    real = float(t.net_pct.mean())
    return {'trades with a control': used, 'median number of control stocks': float(np.median(pool or [0])),
            'control net % per trade': float(mean.mean()), 'range 95%': stats.interval(mean),
            'real net % per trade': real, 'p one-sided': float((1 + np.sum(mean >= real)) / (1 + draws))}


def _main_lengths(events: pd.DataFrame, q: float) -> np.ndarray:
    """b-to-R session lengths observed in the main-rule signals, with one day as the fallback."""
    a = above(events, replace(MAIN, quantile=q))
    if MAIN.group == 'any':
        s = a
    elif MAIN.group == 'unreadable':
        s = a[(a.kind == 'unreadable').to_numpy()]
    else:
        up = (a.kind == 'eps').to_numpy() & a.up.to_numpy(bool)
        s = a[up if MAIN.group == 'up' else ~up]
    lens = np.unique((s.R - s.b).to_numpy(np.int64))
    lens = lens[lens > 0]
    return lens if len(lens) else np.array([1], np.int64)


def jumps(m: Market, events: pd.DataFrame, filings: pd.DataFrame, spy: bench.Bench, q: float,
          lengths: np.ndarray | None = None) -> pd.DataFrame:
    """Moves from b to R above the same quarterly cut-off, over every session length seen in main-rule
    signals, with no Item 2.02 filing whose reaction session lies in [b - 10, R + 10]."""
    b = m.bars
    cuts = thresholds(events, q)
    cut = np.array([cuts.get(int(x), np.inf) for x in m.sess.quarter])
    if lengths is None:
        lengths = _main_lengths(events, q)
    use = sorted({int(x) for x in np.atleast_1d(lengths) if int(x) > 0})
    news = np.sort(filings.cik.to_numpy()[filings.R >= 0] * STEP + filings.R.to_numpy()[filings.R >= 0])
    found = []
    for length in use:
        for lo in range(1, len(b.key), 2_000_000):            # in blocks, to keep the memory peak low
            row = np.arange(lo, min(lo + 2_000_000, len(b.key)))
            if length == 1:
                ok = b.key[row] == b.key[row - 1] + 1
                row_b, row_r = row[ok] - 1, row[ok]
            else:
                target = b.key[row] - length
                pos = np.searchsorted(b.key, target)
                good = pos < len(b.key)
                pos_safe = np.where(good, pos, 0)
                ok = good & (b.key[pos_safe] == target)
                row_b, row_r = pos_safe[ok], row[ok]
                ok = (b.key[row_b] // STEP == b.key[row_r] // STEP) if len(row_r) else np.zeros(0, bool)
                row_b, row_r = row_b[ok], row_r[ok]
            if not len(row_r):
                continue
            s = b.key[row_r] // STEP
            r = (b.key[row_r] % STEP).astype(np.int64)
            bs = r - length
            keep = m.common[s] & (m.cik[s] >= 0) & (bs >= 0)
            row_b, row_r, s, r, bs = row_b[keep], row_r[keep], s[keep], r[keep], bs[keep]
            if not len(r):
                continue
            comp = np.ones(len(r))
            for d in range(1, length + 1):
                comp *= 1 + spy.cc[r - length + d]
            ear = (b.close[row_r] * b.adj[row_r] / (b.close[row_b] * b.adj[row_b]) - 1
                   - (comp - 1))
            keep = np.isfinite(ear) & (ear > cut[r]) & (ear > 0) & (b.close[row_b] >= MIN_CLOSE)
            if keep.any():
                found.append((row_r[keep], row_b[keep], ear[keep], s[keep], bs[keep], r[keep]))
    if found:
        row_r, row_b, ear, s, bs, r = (np.concatenate(x) for x in zip(*found, strict=True))
    else:
        row_r = row_b = s = bs = r = np.zeros(0, np.int64)
        ear = np.zeros(0, float)
    news_key = m.cik[s] * STEP + r
    low_key = m.cik[s] * STEP + np.maximum(bs - 10, 0)
    quiet = np.searchsorted(news, news_key + 10, 'right') == np.searchsorted(news, low_key, 'left')
    row_r, row_b, ear, s, bs, r = row_r[quiet], row_b[quiet], ear[quiet], s[quiet], bs[quiet], r[quiet]
    dv, n = b.liquidity(s, bs)
    ok = (dv >= MIN_DOLLAR_VOLUME) & (n >= MIN_TRADED)
    row_r, row_b, ear, s, bs, r, dv = row_r[ok], row_b[ok], ear[ok], s[ok], bs[ok], r[ok], dv[ok]
    day = m.sess.day[r]
    name = (pd.Series(m.sids[s]).astype(str) + '@' + pd.Series(day).astype(str)
            + '@' + pd.Series((r - bs).astype(str)))
    return pd.DataFrame({
        'accession': name, 'cik': m.cik[s], 'sid': s, 'b': bs, 'R': r, 'ear': ear, 'dv60': dv,
        'close_b': b.close[row_b], 'kind': 'not_read', 'up': False, 'quarter': m.sess.quarter[r],
        'known': False, 'acc_ns': 0, 'filing_day': day.astype('datetime64[s]'), 'real': False})


def _true_item_windows(m: Market, filings: pd.DataFrame, delay: int = 0,
                       hold: int = 20) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Same company, true Item 2.02 filing dates: from the start of the true event to the planned exit."""
    f = filings.reset_index(drop=True)
    d = date_events(f.known.to_numpy(bool), f.acc_ns.to_numpy(np.int64), f.filing_day.to_numpy(),
                    f.report_day.to_numpy(), m.sess)
    b, R, k = d['b'].astype(np.int64), d['R'].astype(np.int64), d['k']
    report = f.report_day.to_numpy().astype('datetime64[D]')
    has_report = ~np.isnat(report)
    report_at = m.sess.last_before(np.where(has_report, report, m.sess.day[0]))
    start = np.where((k > 1) & has_report, np.minimum(b, np.maximum(report_at, R - 10)), b)
    exit_ = R + 1 + delay + hold
    ok = f.is_8k.to_numpy(bool) & (R >= 0) & (b >= 0)
    return f.cik.to_numpy(np.int64)[ok], start[ok], exit_[ok]


def _drop_fake_overlaps(fake: pd.DataFrame, true: tuple[np.ndarray, np.ndarray, np.ndarray],
                        delay: int = 0, hold: int = 20) -> pd.DataFrame:
    """Moved events whose b-to-exit window overlaps a true Item 2.02 event of the same company."""
    if not len(fake):
        return fake
    tc, ts, tx = true
    by_cik: dict[int, list[tuple[int, int]]] = {}
    for c, a, z in zip(tc, ts, tx, strict=True):
        by_cik.setdefault(int(c), []).append((int(a), int(z)))
    b_fake = fake.b.to_numpy(np.int64)
    x_fake = fake.R.to_numpy(np.int64) + 1 + delay + hold
    c_fake = fake.cik.to_numpy(np.int64)
    keep = np.ones(len(fake), bool)
    for i in range(len(fake)):
        for a, z in by_cik.get(int(c_fake[i]), ()):
            if b_fake[i] <= z and a <= x_fake[i]:
                keep[i] = False
                break
    return fake[keep].reset_index(drop=True)


def breakeven_position(m: Market, sig: pd.DataFrame, f: Fills, s: Setting) -> float:
    """Smallest target position (USD, 5% steps) from which on the average executed main-rule trade has a net
    gain per USD of target position size, else inf."""
    pref = np.empty(len(sig), np.int64)
    pref[np.lexsort((sig.sid.to_numpy(), sig.accession.to_numpy(str), -sig.ear))] = np.arange(len(sig))
    take = allocate(f.e, f.x, pref, sig.cik.to_numpy(), s.slots)
    sig, f = sig[take].reset_index(drop=True), f.pick(take)
    sizes = 50 * 1.05 ** np.arange(200)
    good = [False] * len(sizes)
    for i, size in enumerate(sizes):
        ok = whole_shares(size, f.p_in) >= 1
        if ok.any():
            c = settle(m, f.pick(ok), sig.dv60.to_numpy(float)[ok], replace(s, position=float(size)))
            good[i] = float(np.mean(c['net'] / float(size))) > 0
    bad = [i for i, g in enumerate(good) if not g]
    start = bad[-1] + 1 if bad else 0
    return float(sizes[start]) if start < len(sizes) else float('inf')


def equal_position_days(m: Market, r: Run, b: bench.Bench) -> dict[str, float]:
    """Test 11: every position counts the same on every day, whatever its value."""
    led, n = r.ledger, m.end + 1
    k = led.hours != 0
    t, v = led.t[k], led.value[k]
    back = np.select([led.hours[k] == BOUGHT, led.hours[k] == HELD], [b.oc[t], b.cc[t]], b.co[t])
    size = np.maximum(np.bincount(t, minlength=n), 1)
    a, z = int(t.min()), int(t.max())
    d = pd.DataFrame({'y': np.bincount(t, led.pnl[k] / v, n) / size, 'X_spy': np.bincount(t, back, n) / size,
                      'E': np.bincount(t, led.hours[k] != BOUGHT, n) / size, 'rf': m.rf[:n]})
    return regress(d.iloc[a:z + 1])


def groups(t: pd.DataFrame) -> dict[str, dict]:
    def table(label: pd.Series) -> dict[str, dict]:
        g = t.groupby(label, observed=True).net_pct
        return {str(k): {'trades': len(v), 'net_pct': float(v.mean())} for k, v in g}

    dv = pd.cut(t.dv60 / 1e6, [0, 25, 100, 500, np.inf], right=False).astype(str) + ' M USD'
    price = pd.cut(t.entry_price, [0, 10, 25, 50, 100, np.inf], right=False).astype(str) + ' USD'
    best = t.net.nlargest(max(1, int(np.ceil(len(t) / 100)))).index
    by_company = t.groupby('cik').net.sum().sort_values(ascending=False)
    total = float(t.net.sum())
    return {'by year of entry': table(t.entry_date.dt.year), 'by dollar volume': table(dv),
            'by price': table(price), 'by surprise figure': table(t.surprise),
            'net % per trade without the best 1%': float(t.net_pct.drop(best).mean()),
            'net USD without the best 1%': float(t.net.drop(best).sum()),
            'share of profit from the ten best companies':
                float(by_company.head(10).sum() / total) if total > 0 else None}


def not_read(m: Market, events: pd.DataFrame, settings: tuple[Setting, ...], period: Period) -> pd.DataFrame:
    """Events above the cut-off of any of the settings, tradable inside the period, without a row in
    eps.parquet (section 12a, reading 26), and the settings that need them."""
    found = []
    for s in settings:
        a, _ = in_period(m, above(events, s), s, period)
        found.append(a[a.kind == 'not_read'].assign(needed_by=s.name))
    f = pd.concat(found, ignore_index=True)
    who = f.groupby('accession').needed_by.agg(' '.join)
    f = f.drop_duplicates('accession').sort_values('accession')
    return pd.DataFrame({'accession': f.accession, 'cik': f.cik, 'sid': m.sids[f.sid.to_numpy(np.int64)],
                         'R_date': m.sess.day[f.R.to_numpy(np.int64)],
                         'needed_by': f.accession.map(who)}).reset_index(drop=True)


def touched(x: Loaded, trades: pd.DataFrame, u: bench.Universe) -> pd.DataFrame:
    """The series without an end row, with the main trades still open at their last bar or later, and whether
    they were in the basket at that time. They are held at the last price (section 12a, reading 34)."""
    s = x.silent.drop(columns='code', errors='ignore').copy()
    if not len(s):
        return s
    day = x.market.sess.day
    s['main_trades_open_then'] = [int(np.sum((trades.sid == a) & (trades.exit_date > b)))
                                  for a, b in zip(s.sid, s.last_bar, strict=True)]
    at = [np.flatnonzero(day[u.ends] <= b)[-1:] for b in s.last_bar.to_numpy().astype('datetime64[D]')]
    s['in_the_basket_then'] = [bool(len(k) and np.isin(c, u.members[k[0]]))
                               for k, c in zip(at, x.silent.code, strict=True)]
    return s


def study(x: Loaded, period: Period, draws: int = DRAWS, small: int = CONTROL_DRAWS,
          extra: bool = True) -> dict[str, object]:
    """Returns the summary, the trades and the daily table of every setting."""
    m = x.market
    last = int(m.sess.last_on_or_before(period.last_exit))
    events, funnel = build_events(x.filings, x.eps, m)
    lost = not_read(m, events, (MAIN, *NEIGHBOURS), period)
    if len(lost):                                                   # before any profit is computed
        raise NotReadError(lost)
    first_entry = m.sess.first_on_or_after(period.first_base)
    spy = bench.spy(m)
    u = bench.universe(m, first_entry - 25, last)
    ew = bench.equal_weight(m, u, last)
    tables: dict[str, tuple[pd.DataFrame, pd.DataFrame]] = {}

    def go(s: Setting, ev: pd.DataFrame = events, cuts: dict[int, float] | None = None, n: int = 0,
           required: bool = True) -> dict:
        r = run(m, ev, s, period, cuts)
        if not len(r.trades) and not required:
            return {'trades': 0, 'skipped': r.skipped}
        d = daily(m, r, spy, ew)
        tables[s.name] = (r.trades, d)
        return measure(m, r, d, n)

    out: dict[str, object] = {'WARNINGS': x.warnings, 'period': period.name, 'notes': x.notes,
                              'funnel': funnel,
                              'thresholds': {f'{1970 + k // 4}Q{k % 4 + 1}': v
                                             for k, v in thresholds(events, MAIN.quantile).items()},
                              'basket size': [len(v) for v in u.members]}
    main = go(MAIN, n=draws)
    near = {s.name: go(s) for s in NEIGHBOURS}
    out |= {'main': main, 'neighbours': near, 'gate': gate(period, main, near)}
    silent = touched(x, tables['main'][0], u)
    out['series that stop without a row in delist.parquet'] = {'series': len(silent)} | {
        name: int((silent[c] > 0).sum()) if len(silent) else 0
        for name, c in (('with an open main trade', 'main_trades_open_then'),
                        ('in the basket then', 'in_the_basket_then'))}
    if not extra:
        return {'summary': out, 'tables': tables, 'silent': silent}
    r = run(m, events, MAIN, period)
    d = tables['main'][1]
    sig, f, _ = candidates(m, events, MAIN, period)
    t = r.trades
    tests: dict[str, object] = {'1 entry one session later': go(replace(MAIN, name='delay1', delay=1))}
    tests['2 costs'] = {
        s.name: go(s) for s in (replace(MAIN, name='cost_1.5x', cost_mult=1.5), replace(
            MAIN, name='cost_2x', cost_mult=2.0), replace(MAIN, name='tiered', plan='tiered'), replace(
            MAIN, name='spread_second', spread='second'))}
    tests['2 break-even'] = {'multiple of all costs': float(t.gross.sum() / t.cost.sum()),
                             'position USD, fixed': breakeven_position(m, sig, f, MAIN),
                             'position USD, tiered':
                                 breakeven_position(m, sig, f, replace(MAIN, plan='tiered'))}
    tests['3 and 10 groups'] = groups(t)
    tests['4 random control'] = random_control(m, u, _dated(x, m), r, last, small)
    tests['5 earnings not up'] = go(
        replace(MAIN, name='not_up', group='not_up', slots=UNLIMITED_SLOTS), required=False)
    tests['5 earnings unreadable'] = go(
        replace(MAIN, name='unreadable', group='unreadable', slots=UNLIMITED_SLOTS), required=False)
    any_ = replace(MAIN, group='any')
    jump = jumps(m, events, _dated(x, m), spy, MAIN.quantile)
    tests['6 jumps without a filing'] = go(replace(any_, name='jumps', slots=UNLIMITED_SLOTS), jump,
                                           thresholds(events, MAIN.quantile), required=False)
    fake, _ = build_events(x.filings, x.eps, m, shift=-30)
    fake = _drop_fake_overlaps(fake, _true_item_windows(m, x.filings, MAIN.delay, MAIN.hold),
                               MAIN.delay, MAIN.hold)
    tests['7 fake dates, jump only'] = go(replace(any_, name='fake_any', slots=UNLIMITED_SLOTS), fake,
                                          required=False)
    unread = not_read(m, fake, (MAIN,), period)
    tests['7 fake dates, with the later earnings figure (looks ahead)'] = go(
        replace(MAIN, name='fake_up', slots=UNLIMITED_SLOTS), fake, required=False) if not len(unread) else {
            'left out': f'{len(unread)} filings above the cut-off of the fake dates were never read'}
    label = np.unique(m.sic2, return_inverse=True)[1]
    ind = bench.equal_weight(m, u, last, label)
    d_ind = d.assign(X_ind=_industry(m, r, ind, ew, label)[int(r.ledger.t.min()):int(r.ledger.t.max()) + 1])
    tests['8 own industry'] = regress(d_ind, 'X_ind')
    if x.factors is not None:
        fx = x.factors[m.sess.exact(d.date.to_numpy())]
        if not np.isfinite(fx).all():
            raise ValueError('factor returns are missing inside the period')
        for name, f3 in (('8 factors times the share of the capital invested', fx * d.E.to_numpy()[:, None]),
                         ('8 factors as they are', fx)):
            fit = stats.newey_west((d.y - d.E * d.rf).to_numpy(), f3, MAIN_LAG)
            tests[name] = {k: {'coef': float(c), 't': float(v)} for k, c, v in zip(
                ('constant', 'market', 'size', 'momentum'), fit.coef, fit.t, strict=True)}
    if x.spy_dividends is not None:
        dv = d.assign(X_spy=daily(m, r, bench.spy(m, x.spy_dividends), ew).X_spy)
        tests['9 SPY with dividends after tax'] = regress(dv)
    tests['11 equal weight per position and day'] = {'spy': equal_position_days(m, r, spy),
                                                     'ew': equal_position_days(m, r, ew)}
    if m.no_reason is not None and m.no_reason.any():               # section 12a, reading 10
        soft = replace(m, haircut=np.where(m.no_reason, 0.0, m.haircut))
        r_soft = run(soft, events, MAIN, period)
        tests['delisted without a known reason: no loss'] = measure(
            soft, r_soft, daily(soft, r_soft, spy, bench.equal_weight(soft, u, last)), 0)
    out['tests'] = tests
    out['small accounts'] = {n: small_accounts(m, events, period, n, small) for n in (10, 2)}
    return {'summary': out, 'tables': tables, 'silent': silent}


def _dated(x: Loaded, m: Market) -> pd.DataFrame:
    """All filings (also the dropped ones) with their reaction session."""
    f = x.filings
    d = date_events(f.known.to_numpy(bool), f.acc_ns.to_numpy(np.int64), f.filing_day.to_numpy(),
                    f.report_day.to_numpy(), m.sess)
    return f.assign(R=d['R'])


def _industry(m: Market, r: Run, ind: bench.Bench, ew: bench.Bench, label: np.ndarray) -> np.ndarray:
    """Exposure to the equal-weight basket of the stock's own two-digit SIC peers in the basket, leaving the
    stock itself out; when fewer than five peers are in the basket that month, the whole basket is used."""
    led = r.ledger
    code = {v: i for i, v in enumerate(m.sids)}
    trade_code = r.trades.sid.map(code).to_numpy()
    trade_unknown = m.sic2[trade_code] < 0
    groups = ind.groups
    if groups is None:                                             # a plain basket passed without groups
        g = label[trade_code][led.trade]
        unknown = trade_unknown[led.trade]
        out = np.zeros(m.end + 1)
        for hours, a, b in ((BOUGHT, ind.oc, ew.oc), (HELD, ind.cc, ew.cc), (LEFT, ind.co, ew.co)):
            k = led.hours == hours
            t = led.t[k]
            own = np.where(unknown[k], np.nan, a[g[k], t])
            out += np.bincount(t, led.value[k] * np.where(np.isfinite(own), own, b[t]), m.end + 1)
        return out / r.setting.capital
    peer: dict[int, bench.Bench] = {}
    out = np.zeros(m.end + 1)
    for hours, attr in ((BOUGHT, 'oc'), (HELD, 'cc'), (LEFT, 'co')):
        k = led.hours == hours
        if not k.any():
            continue
        t, value, tr = led.t[k], led.value[k], led.trade[k]
        cs = trade_code[tr]
        valid = ~trade_unknown[tr]
        own = np.full(len(t), np.nan)
        for c in np.unique(cs[valid]):
            if int(c) not in peer:
                peer[int(c)] = groups.peer(int(c), 5)
            arr = getattr(peer[int(c)], attr)
            sel = valid & (cs == c)
            own[sel] = arr[t[sel]]
        back = getattr(ew, attr)
        benchmark = np.where(np.isfinite(own), own, back[t])
        out += np.bincount(t, value * benchmark, m.end + 1)
    return out / r.setting.capital
