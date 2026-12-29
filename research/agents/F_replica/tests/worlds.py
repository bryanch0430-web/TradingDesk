"""Second attack: a writer of small frozen folders and a third simulator in plain loops. Neither imports the
program under test; both were written from RESEARCH_PLAN.md and FROZEN_FORMAT.md alone.

All days are ISO strings, a price path is {day: (open, close)}, None = no price."""

import bisect
import datetime as dt
import hashlib
import json
import math
import pathlib
from zoneinfo import ZoneInfo

import exchange_calendars as xc
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

NY, UTC = ZoneInfo('America/New_York'), dt.UTC
_S = xc.get_calendar('XNYS', start='2003-06-02', end='2020-12-31').schedule
DAYS = [str(d.date()) for d in _S.index]
CLOSE = [c.to_pydatetime() for c in _S['close']]
NUMBER = {d: i for i, d in enumerate(DAYS)}
SPREAD = {2004: (40, 10, 8, 2, 4, 1), 2010: (20, 5, 4, 1, 2, 0.5)}  # base, open, auction at 1e7 and 1e9 USD


def go(day: str, n: int) -> str:
    """n sessions later."""
    return DAYS[NUMBER[day] + n]


def flat(first: str, last: str, p: float) -> dict[str, tuple[float | None, float | None]]:
    a, z = bisect.bisect_left(DAYS, first), bisect.bisect_right(DAYS, last)
    return dict.fromkeys(DAYS[a:z], (p, p))


class Folder:
    def __init__(self, first: int = 2004, last: int = 2014) -> None:
        self.first, self.last = first, last
        self.bars, self.events, self.securities, self.delist, self.eps = [], [], [], [], []
        self.companies: dict[int, int] = {}
        self.rate = 2.52  # percent a year: one hundredth of a percent a day

    def stock(
        self,
        sid: int,
        path: dict,
        dv: float | dict = 1e8,
        adj: dict | None = None,
        cik: int | None = None,
        symbol: str | None = None,
        category: str = 'common',
        exchange: str = 'NYSE',
    ) -> int:
        """`adj` = {first day: factor}. `dv` = one figure, or {first day: figure}."""

        def step(table: dict, day: str, start: float) -> float:
            for since, v in sorted(table.items()):
                start = v if day >= since else start
            return start

        name = symbol or f'X{sid}'
        for d, (o, c) in path.items():
            v = step(dv, d, 1e8) if isinstance(dv, dict) else dv
            self.bars.append((sid, name, d, o, c, v, step(adj or {}, d, 1.0)))
        self.securities.append(
            (sid, None if sid == 1 else cik or sid, name, category, exchange, category == 'common')
        )
        self.companies[cik or sid] = 2834
        return sid

    def filing(
        self,
        sid: int | None,
        accepted: str | None,
        report: str | None,
        *,
        cik: int | None = None,
        filed: str | None = None,
        form: str = '8-K',
        items: str = '2.02,9.01',
        drop: str = '',
        category: str = 'common',
        exchange: str = 'NYSE',
        eps: tuple | None = (1.1, 1.0, 'table:diluted', 'ok'),
        acc: str | None = None,
    ) -> str:
        """`accepted` = 'YYYY-MM-DD HH:MM[:SS]' in New York. eps = None: no row in eps.parquet."""
        acc = acc or f'{len(self.events) + 1:010d}-05-{len(self.events) + 1:06d}'
        when = (
            None
            if accepted is None
            else dt.datetime.fromisoformat(accepted).replace(tzinfo=NY).astimezone(UTC)
        )
        self.events.append(
            (
                len(self.events),
                cik or sid,
                acc,
                form,
                '' if sid is None else f'X{sid}',
                sid,
                category,
                exchange,
                when,
                filed or accepted[:10],
                report,
                items,
                drop,
            )
        )
        if eps:
            self.eps.append((acc, eps[0], eps[1], None, None, eps[2], 1.0, eps[3]))
        return acc

    def ends(self, sid: int, last_day: str, reason: str, exchange: str = 'NYSE') -> None:
        self.delist.append((sid, last_day, reason, exchange))

    def write(self, out: pathlib.Path) -> pathlib.Path:
        out.mkdir(parents=True, exist_ok=True)
        day = lambda x: pd.to_datetime(pd.Series(x))  # noqa: E731
        b = pd.DataFrame(self.bars, columns=['sid', 'symbol', 'd', 'open_ok', 'close_ok', 'dv', 'adj'])
        b = b.astype({'sid': 'int32', 'open_ok': float, 'close_ok': float, 'dv': float, 'adj': float})
        year = b.d.str[:4].astype(int)
        for y in range(self.first, self.last + 1):
            t = b[year == y].copy()
            t['d'] = pd.to_datetime(t.d).dt.date
            t.to_parquet(out / f'bars_{y}.parquet', index=False)
        e = pd.DataFrame(
            self.events,
            columns=[
                'event_id',
                'cik',
                'accession',
                'form',
                'symbol',
                'sid',
                'category',
                'exchange',
                'acceptance',
                'filing_date',
                'report_date',
                'items',
                'drop_reason',
            ],
        )
        e['sid'], e['cik'] = e.sid.astype('Int32'), e.cik.astype('int64')
        e['acceptance'] = pd.to_datetime(e.acceptance, utc=True)
        e['filing_date'], e['report_date'] = day(e.filing_date), day(e.report_date)
        e.to_parquet(out / 'events.parquet', index=False)
        s = pd.DataFrame(
            self.securities, columns=['sid', 'cik', 'symbol', 'category', 'exchange', 'is_common']
        )
        s.astype({'sid': 'int32', 'cik': 'Int64'}).to_parquet(out / 'securities.parquet', index=False)
        d = pd.DataFrame(self.delist, columns=['sid', 'last_day', 'reason', 'exchange']).astype(
            {'sid': 'int32'}
        )
        d['last_day'] = pd.to_datetime(d.last_day)
        d.to_parquet(out / 'delist.parquet', index=False)
        pd.DataFrame(
            self.eps,
            columns=[
                'accession',
                'eps',
                'eps_year_ago',
                'net_income',
                'net_income_year_ago',
                'method',
                'confidence',
                'status',
            ],
        ).astype(
            {'eps': float, 'eps_year_ago': float, 'net_income': float, 'net_income_year_ago': float}
        ).to_parquet(out / 'eps.parquet', index=False)
        pd.DataFrame({'cik': list(self.companies), 'sic': list(self.companies.values())}).to_parquet(
            out / 'companies.parquet', index=False
        )
        rows = ['model,year,adv_usd,base_bps,surcharge_open_bps,surcharge_auction_bps']
        for model, more in (('main', 1), ('second', 2)):
            for y in range(2004, 2021):
                g = [more * v if y >= 2018 else v for v in SPREAD[2010 if y >= 2010 else 2004]]
                rows += [f'{model},{y},1e7,{g[0]},{g[2]},{g[4]}', f'{model},{y},1e9,{g[1]},{g[3]},{g[5]}']
        (out / 'spread.csv').write_text('\n'.join(rows) + '\n')
        f = pd.DataFrame(
            np.random.default_rng(0).normal(0, 0.005, (len(DAYS), 7)),
            index=pd.DatetimeIndex(DAYS),
            columns=['Mkt-RF', 'SMB', 'HML', 'RMW', 'CMA', 'Mom', 'RF'],
        )
        f.to_parquet(out / 'factors.parquet')
        noon = [
            int(dt.datetime.fromisoformat(d + 'T17:00:00+00:00').timestamp()) for d in ['2003-05-30', *DAYS]
        ]

        def yahoo(name: str, events: dict) -> None:
            (out / name).write_text(
                json.dumps(
                    {
                        'chart': {
                            'result': [
                                {
                                    'meta': {'gmtoffset': -18000},
                                    'timestamp': noon,
                                    'events': events,
                                    'indicators': {'quote': [{'close': [self.rate] * len(noon)}]},
                                }
                            ]
                        }
                    }
                )
            )

        yahoo('irx.json', {})
        yahoo('spy.json', {'dividends': {'x': {'amount': 0.5, 'date': noon[500]}}})
        (out / 'MADE_UP').write_text('made up\n')
        (out / 'checksums.txt').write_text(
            ''.join(
                f'{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n'
                for p in sorted(out.iterdir())
                if p.name not in ('MADE_UP', 'checksums.txt')
            )
        )
        return out


# ------------------------------------------------------------------------------------- the simulator
class Plain:
    """The study from a frozen folder, one filing, one position and one day at a time."""

    def __init__(self, folder: pathlib.Path, first: int, until: str) -> None:
        self.until, self.end = until, bisect.bisect_right(DAYS, until) - 1
        self.price: dict[int, dict[int, tuple]] = {}
        frames = [pd.read_parquet(folder / f'bars_{y}.parquet') for y in range(first, int(until[:4]) + 1)]
        self.symbol = {}
        for t in pd.concat(frames).itertuples():
            i = NUMBER[str(t.d)[:10]]
            if i <= self.end:
                ok = [
                    round(float(v), 4) if v == v and v is not None and v > 0 else None
                    for v in (t.open_ok, t.close_ok)
                ]
                self.price.setdefault(int(t.sid), {})[i] = (
                    *ok,
                    float(t.dv) if t.dv == t.dv else 0.0,
                    float(t.adj),
                )
        sec = pd.read_parquet(folder / 'securities.parquet')
        self.common = {
            int(s.sid)
            for s in sec.itertuples()
            if s.category == 'common' and s.exchange in ('NYSE', 'AMEX', 'NASDAQ') and s.sid in self.price
        }
        self.gone, self.loss = {}, {}  # reading 34: only this file tells an end
        for d in pd.read_parquet(folder / 'delist.parquet').itertuples():
            self.gone[int(d.sid)] = NUMBER[str(d.last_day)[:10]]
            self.loss[int(d.sid)] = (
                0 if d.reason == 'takeover' else 0.3 if d.exchange in ('NYSE', 'AMEX') else 0.55
            )
        self.events = pd.read_parquet(folder / 'events.parquet')
        self.eps = {e.accession: e for e in pd.read_parquet(folder / 'eps.parquet').itertuples()}
        self.table = {}
        for r in pd.read_csv(folder / 'spread.csv').itertuples():
            self.table.setdefault((r.model, r.year), []).append(
                (r.adv_usd, r.base_bps, r.surcharge_open_bps, r.surcharge_auction_bps)
            )
        self.rf = {i: 2.52 / 100 / 252 for i in range(len(DAYS))}

    def close(self, sid: int, i: int, adjusted: bool = True) -> float | None:
        p = self.price.get(sid, {}).get(i)
        return None if p is None or p[1] is None else p[1] * (p[3] if adjusted else 1)

    def last(self, sid: int, i: int, since: int = 0) -> tuple[float, float] | None:
        """(price, factor) of the last closing price up to session i, not before `since`."""
        for k in range(i, since - 1, -1):
            p = self.price[sid].get(k)
            if p is not None and p[1] is not None:
                return p[1], p[3]
        return None

    def volume(self, sid: int, i: int) -> tuple[float, int]:
        v = [self.price.get(sid, {}).get(k, (0, 0, 0.0, 0))[2] for k in range(i - 59, i + 1)]
        v = sorted(v)
        return (v[29] + v[30]) / 2, sum(x > 0 for x in v)

    def tradable(self, sid: int, i: int) -> float | None:
        """Median volume if the price and volume rule holds at the close of session i."""
        p = self.close(sid, i, False)
        v, n = self.volume(sid, i)
        return v if p is not None and p >= 5 and n >= 55 and v >= 10_000_000 else None

    def eligible(self, shift: int = 0, drop_overlaps: bool = False) -> list[dict]:
        rows = []
        for e in self.events.itertuples():
            t = None if pd.isna(e.acceptance) else e.acceptance.to_pydatetime()
            day = str(e.filing_date)[:10] if t is None else str(t.astimezone(NY).date())
            if day <= self.until:
                rows.append((e, t, day))
        out, family, best, true_windows = [], {}, {}, {}
        for e, t, day in rows:
            order = (t is None, 0 if t is None else t.timestamp(), e.accession)
            family.setdefault(e.cik, []).append((dt.date.fromisoformat(day), order, e.accession))
            if drop_overlaps and e.form == '8-K':
                if t is None:
                    tr = next((i for i, d in enumerate(DAYS) if d > day), None)
                    tb = max(i for i, d in enumerate(DAYS) if d <= day)
                else:
                    tr = next((i for i, c in enumerate(CLOSE) if c > t), None)
                    tb = max(i for i, c in enumerate(CLOSE) if c < t)
                rep = None if pd.isna(e.report_date) else str(e.report_date)[:10]
                between = 0 if rep is None else sum(rep < d <= day for d in DAYS)
                if between == 1 and rep is not None:
                    tb = max(i for i, d in enumerate(DAYS) if d < rep)
                if tr is not None and tb >= 0:
                    start = tb
                    if between > 1 and rep is not None:
                        before = [i for i, d in enumerate(DAYS) if d < rep]
                        if before:
                            start = min(tb, max(before[-1], tr - 10))
                    true_windows.setdefault(int(e.cik), []).append((start, tr + 21))
        for e, t, day in rows:
            here = (t is None, 0 if t is None else t.timestamp(), e.accession)
            earlier = False
            for other, order, name in family[e.cik]:
                apart = (dt.date.fromisoformat(day) - other).days
                if name != e.accession and (0 < apart <= 45 or (apart == 0 and order < here)):
                    earlier = True
            if e.form != '8-K' or '2.02' not in e.items.split(',') or day < '2004-08-23' or earlier:
                continue
            if (
                e.drop_reason
                or e.category != 'common'
                or not e.exchange
                or pd.isna(e.sid)
                or pd.isna(e.report_date)
            ):
                continue
            report = str(e.report_date)[:10]
            between = sum(report < d <= day for d in DAYS)
            if between > 1:
                continue
            if t is None:
                r = next((i for i, d in enumerate(DAYS) if d > day), None)
                b = max(i for i, d in enumerate(DAYS) if d <= day)
            else:
                r = next((i for i, c in enumerate(CLOSE) if c > t), None)
                b = max(i for i, c in enumerate(CLOSE) if c < t)
            if between == 1:
                b = max(i for i, d in enumerate(DAYS) if d < report)
            if r is None:
                continue
            b, r, sid = b + shift, r + shift, int(e.sid)
            if drop_overlaps and any(b <= z and a <= r + 21 for a, z in true_windows.get(int(e.cik), ())):
                continue
            if r > self.end:
                continue
            size = self.volume(sid, b)[0]  # two classes: the larger one
            if best.setdefault((e.cik, e.accession), (size, sid))[0] < size:
                out = [o for o in out if (o['cik'], o['acc']) != (e.cik, e.accession)]
                best[e.cik, e.accession] = (size, sid)
            if best[e.cik, e.accession][1] != sid:
                continue
            v = self.tradable(sid, b)
            c0, c1 = self.close(sid, b), self.close(sid, r)
            if v is None or c1 is None or self.gone.get(sid, 10**9) < r:
                continue
            ear = c1 / c0 - self.close(1, r) / self.close(1, b)
            x = self.eps.get(e.accession)
            kind = (
                'none'
                if x is None
                else 'bad'
                if x.status != 'ok'
                else 'up'
                if x.eps > x.eps_year_ago
                else 'down'
            )
            out.append(
                {
                    'acc': e.accession,
                    'cik': int(e.cik),
                    'sid': sid,
                    'b': b,
                    'R': r,
                    'ear': ear,
                    'v': v,
                    'kind': kind,
                    'q': DAYS[r][:4] + 'Q' + str((int(DAYS[r][5:7]) + 2) // 3),
                }
            )
        return out

    def signals(self, events: list[dict], q: float, wanted: tuple[str, ...] | None) -> list[dict]:
        cut = {}
        for name in {e['q'] for e in events}:
            x = sorted(e['ear'] for e in events if e['q'] == name)
            if len(x) >= 200:
                at = q * (len(x) - 1)
                k = math.floor(at)
                value = x[k] if k + 1 == len(x) else x[k] * (1 - (at - k)) + x[k + 1] * (at - k)
                y, n = int(name[:4]), int(name[5])
                cut[f'{y + n // 4}Q{n % 4 + 1}'] = value
        out = [
            e | {'cut': cut[e['q']]}
            for e in events
            if e['q'] in cut and e['ear'] > cut[e['q']] and e['ear'] > 0
        ]
        return [e for e in out if wanted is None or e['kind'] in wanted]

    def cost(
        self, n: float, p: float, sale: bool, i: int, v: float, auction: bool, plan: str, model: str
    ) -> float:
        usd = n * p
        if plan == 'fixed':
            c = min(max(0.005 * n, 1.0), usd / 100)
        else:
            c = min(max(0.0035 * n, 0.35), usd / 100)
            c += c * 0.000738 + n * (0.0016 if auction else 0.003) + min(0.0002 * n, usd / 200)
        c += 0.000003 * n + (usd / 1e6 * 20.6 + min(9.79, 0.000195 * n) if sale else 0)
        rows = self.table[model, int(DAYS[i][:4])]
        low, high = rows
        w = min(max((math.log(v) - math.log(low[0])) / (math.log(high[0]) - math.log(low[0])), 0), 1)
        base, at_open, at_auction = (
            math.exp((1 - w) * math.log(a) + w * math.log(z)) for a, z in zip(low[1:], high[1:], strict=True)
        )
        return c + usd * (max(base, 50 / p) + (at_auction if auction else at_open)) / 1e4

    def trade(
        self,
        sig: list[dict],
        first_base: str,
        hold: int = 20,
        slots: int = 100,
        late: int = 0,
        at_close: bool = False,
        plan: str = 'fixed',
        model: str = 'main',
        times: float = 1.0,
        size: float = 1280.0,
    ) -> tuple[dict, dict]:
        """accession -> trade, and session -> [pnl, E, parts], both in USD."""
        side, book, done = int(at_close), [], {}
        day: dict[int, dict] = {}
        fits = [s for s in sig if s['b'] >= NUMBER[first_base] and s['R'] + 1 + late + hold <= self.end]

        def pay(*a: object) -> float:
            return times * self.cost(*a, plan, model)

        for i in range(NUMBER[first_base], self.end + 1):
            today = day.setdefault(i, {'pnl': 0.0, 'E': 0.0, 'parts': []})
            for p in book:
                p['before'] = p['value']
                today['E'] += p['value']
            for p in [p for p in book if self.gone.get(p['sid'], 10**9) < i]:  # before the bell
                got = p['value'] * (1 - self.loss[p['sid']])
                c = pay(p['now'], got / p['now'], True, i, p['v'], at_close) if got else 0.0  # reading 32
                today['pnl'] += got - p['before'] - c
                today['parts'].append(('night', p['before']))
                done[p['acc']] = p | {
                    'x': i,
                    'kind': 'delisted',
                    'out': p['value'] / p['now'],  # reading 35: before the loss
                    'lost': self.loss[p['sid']],
                    'net': got - p['paid'] - p['c0'] - c,
                }
                book.remove(p)

            def sell(i: int = i, today: dict = today) -> None:
                for p in [p for p in book if i >= p['e'] + hold]:
                    bar = self.price[p['sid']].get(i)
                    if bar is None or bar[side] is None:
                        continue
                    n = p['n'] * bar[3] / p['adj']
                    c = pay(n, bar[side], True, i, p['v'], at_close)
                    today['pnl'] += n * bar[side] - p['before'] - c
                    today['parts'].append(('all' if at_close else 'night', p['before']))
                    done[p['acc']] = p | {
                        'x': i,
                        'kind': 'sold',
                        'out': bar[side],
                        'now': n,
                        'net': n * bar[side] - p['paid'] - p['c0'] - c,
                    }
                    book.remove(p)

            def buy(i: int = i, today: dict = today) -> None:
                for s in sorted(
                    (s for s in fits if s['R'] + 1 + late == i), key=lambda s: (-s['ear'], s['acc'])
                ):
                    bar = self.price[s['sid']].get(i)
                    if bar is None or bar[side] is None or self.gone.get(s['sid'], 10**9) < i:
                        continue
                    n = int(round(size * 1e4) // round(bar[side] * 1e4))
                    if n < 1 or len(book) >= slots or any(p['cik'] == s['cik'] for p in book):
                        continue
                    c = pay(n, bar[side], False, i, s['v'], at_close)
                    today['pnl'] -= c
                    book.append(
                        s
                        | {
                            'e': i,
                            'n': n,
                            'now': n,
                            'adj': bar[3],
                            'in': bar[side],
                            'paid': n * bar[side],
                            'c0': c,
                            'value': n * bar[side],
                            'before': n * bar[side],
                            'lost': 0.0,
                        }
                    )

            if not at_close:
                sell()
                buy()
            else:
                sell()
            for p in book:  # mark at the bell
                bar = self.price[p['sid']].get(i)
                if bar is not None and bar[1] is not None:
                    p['now'] = p['n'] * bar[3] / p['adj']
                    p['value'] = p['now'] * bar[1]
                today['pnl'] += p['value'] - p['before']
                today['parts'].append(('day' if p['e'] == i else 'all', p['before']))
            if at_close:
                buy()
            if i == self.end:
                for p in book:
                    c = pay(p['now'], p['value'] / p['now'], True, i, p['v'], at_close)
                    today['pnl'] -= c
                    done[p['acc']] = p | {
                        'x': i,
                        'kind': 'period_end',
                        'out': p['value'] / p['now'],
                        'net': p['value'] - p['paid'] - p['c0'] - c,
                    }
        return done, day

    def spy(self) -> dict[int, tuple[float, float, float]]:
        """session -> (all, day, night)."""
        p, out = self.price[1], {}
        for i in p:
            if i - 1 in p:
                o, c, before = p[i][0], p[i][1], p[i - 1][1]
                out[i] = (c / before - 1, c / o - 1, o / before - 1)
        return out

    def basket(self, first: int) -> dict[int, tuple[float, float, float]]:
        out, hold, total = {}, {}, 0.0
        for i in range(first, self.end + 1):
            if hold:
                at_open = 0.0
                for s, h in hold.items():
                    if self.gone.get(s, 10**9) == i - 1:
                        h['value'] *= 1 - self.loss[s]
                    bar = self.price[s].get(i) if self.gone.get(s, 10**9) >= i else None
                    at_open += h['value'] if bar is None or bar[0] is None else h['n'] * bar[0] * bar[3]
                    if bar is not None and bar[1] is not None:
                        h['value'] = h['n'] * bar[1] * bar[3]
                now = sum(h['value'] for h in hold.values())
                out[i] = (now / total - 1, now / at_open - 1, at_open / total - 1)
                total = now
            if i + 1 == len(DAYS) or DAYS[i + 1][:7] != DAYS[i][:7]:
                hold = {
                    s: {'n': 1 / self.close(s, i), 'value': 1.0}
                    for s in self.common
                    if self.tradable(s, i) is not None and self.gone.get(s, 10**9) >= i
                }
                total = float(len(hold))
        return out

    def daily(self, done: dict, day: dict, capital: float) -> pd.DataFrame:
        a, z = min(t['e'] for t in done.values()), max(t['x'] for t in done.values())
        spy, ew, rows = self.spy(), self.basket(a - 25), []
        at = {'all': 0, 'day': 1, 'night': 2}
        for i in range(a, z + 1):
            d = day[i]
            rows.append(
                {'date': DAYS[i], 'pnl': d['pnl'], 'E': d['E'] / capital, 'rf': self.rf[i]}
                | {
                    name: math.fsum(v * back[i][at[k]] for k, v in d['parts']) / capital
                    for name, back in (('X_spy', spy), ('X_ew', ew))
                }
            )
        return pd.DataFrame(rows)


def write_table(path: pathlib.Path, frame: pd.DataFrame) -> None:
    pq.write_table(pa.Table.from_pandas(frame, preserve_index=False), path)


def nasty(seed: int, stocks: int = 640, last: int = 2006) -> Folder:
    """A random world with everything that went wrong before: halts, days without an opening or closing price,
    bars without volume, several splits, prices near 5 USD, thin stocks, ends with and without a row, renamed
    lines, two classes, amendments and double filings 30 to 60 days apart, late and missing report dates, no
    acceptance time, acceptance at the very bell, on weekends and at night, Item 12, unreadable figures."""
    rng = np.random.default_rng(seed)
    f = Folder(2004, last + 1)
    days = [d for d in DAYS if '2004-01-01' <= d <= f'{last}-12-31']
    n = len(days)
    spy = 100 * np.exp(np.cumsum(rng.normal(0, 0.008, (n, 2)).ravel())).reshape(n, 2)
    f.stock(
        1,
        {d: tuple(np.round(p, 4)) for d, p in zip(days, spy, strict=True)},
        1e10,
        symbol='SPY',
        category='fund',
        exchange='',
    )
    sid = 1000
    kinds, venues = ('partnership', 'canadian', 'adr', 'fund', 'other'), ('NYSE', 'AMEX', 'NASDAQ')
    for k in range(stocks):
        sid, cik = sid + 1, 900_000 + k
        category = 'common' if rng.random() > 0.04 else str(rng.choice(kinds))
        venue = str(rng.choice(venues)) if rng.random() > 0.02 else ''
        logp = np.log(rng.uniform(4.5, 9) if rng.random() < 0.15 else rng.uniform(12, 150))
        size = 10 ** (rng.uniform(6.8, 7.2) if rng.random() < 0.15 else rng.uniform(7.3, 9.8))
        moves = rng.normal(0, 0.012, (n, 2))
        filings = []
        for i in range(int(rng.integers(3, 60)), n - 1, 63):
            i += int(rng.integers(-8, 9))
            if 0 <= i < n:
                filings.append(i)
                moves[
                    max(i - int(rng.integers(0, 2)), 0)
                    if rng.random() < 0.3
                    else min(i + int(rng.integers(0, 2)), n - 1),
                    int(rng.integers(0, 2)),
                ] += rng.normal(0, 0.07)
        price = np.exp(logp + np.cumsum(moves.ravel())).reshape(n, 2)
        factor = np.ones(n)
        for _ in range(int(rng.integers(0, 4)) if rng.random() < 0.4 else 0):
            factor[int(rng.integers(5, n)) :] *= rng.choice([2, 3, 1.5, 0.1, 0.25])
        price = np.round(price / factor[:, None], 4)
        volume = np.round(size * np.exp(rng.normal(0, 0.3, n)), 2)
        volume[rng.random(n) < 0.004] = 0
        here = rng.random(n) > (0.05 if rng.random() < 0.1 else 0.003)
        if rng.random() < 0.25:
            a = int(rng.integers(5, n - 5))
            here[a : a + int(rng.integers(2, 45))] = False
        stop, how = n, rng.random()
        if how < 0.55:
            stop = int(rng.integers(90, n))
        here[stop:] = False
        here[min(stop, n) - 1] = True
        rows = {}
        for i in np.flatnonzero(here):
            o, c = float(price[i, 0]), float(price[i, 1])
            rows[days[i]] = (None if rng.random() < 0.01 else o, None if rng.random() < 0.006 else c)
        dv = {days[i]: float(volume[i]) for i in range(n)}
        adj = {days[i]: float(factor[i]) for i in range(n) if i == 0 or factor[i] != factor[i - 1]}
        f.stock(sid, rows, 0.0, adj, cik, category=category, exchange=venue)
        f.bars[-len(rows) :] = [(*b[:5], dv[b[2]], b[6]) for b in f.bars[-len(rows) :]]
        lines = [(0, sid)]
        if stop < n:
            if how < 0.48:
                f.ends(
                    sid,
                    max(rows),
                    str(rng.choice(['takeover', 'bankruptcy', 'cause', 'unknown'])),
                    venue or 'NASDAQ',
                )
            elif how < 0.52:  # trades again after the end of the files
                f.bars.append((sid, f'X{sid}', go(DAYS[NUMBER[f'{last}-12-29']], 9), 1.0, 1.0, 1e8, 1.0))
            if how < 0.08:  # the line goes on under another number
                sid += 1
                later = {
                    d: (float(price[days.index(d), 0]), float(price[days.index(d), 1])) for d in days[stop:]
                }
                f.stock(sid, later, 0.0, adj, cik, category=category, exchange=venue)
                f.bars[-len(later) :] = [(*b[:5], dv[b[2]], b[6]) for b in f.bars[-len(later) :]]
                lines.append((stop, sid))
        second = None
        if rng.random() < 0.05:  # another class with other volume
            sid += 1
            other = {
                d: (None if o is None else round(o * 1.1, 4), None if c is None else round(c * 1.12, 4))
                for d, (o, c) in rows.items()
            }
            f.stock(
                sid, other, size * float(rng.choice([0.4, 2.5])), adj, cik, category=category, exchange=venue
            )
            second = sid
            if stop < n:
                f.ends(sid, max(rows), 'takeover', venue or 'NASDAQ')
        for i in filings:
            again = (
                [0]
                + ([int(rng.integers(28, 34))] if rng.random() < 0.06 else [])
                + ([int(rng.integers(0, 2))] if rng.random() < 0.04 else [])
            )
            for g in again:
                j = min(i + g, n - 1)
                one(f, rng, cik, [s for a, s in lines if a <= j][-1], days[j], category, venue, second)
    return f


def one(
    f: Folder,
    rng: np.random.Generator,
    cik: int,
    sid: int,
    day: str,
    category: str,
    venue: str,
    second: int | None,
) -> None:
    how, d = rng.random(), dt.date.fromisoformat(day)
    if how < 0.42:
        when = f'{day} {rng.integers(6, 9):02d}:{rng.integers(0, 60):02d}:{rng.integers(0, 60):02d}'
    elif how < 0.84:
        when = f'{day} {rng.integers(16, 24):02d}:{rng.integers(1, 60):02d}:{rng.integers(0, 60):02d}'
    elif how < 0.92:
        when = f'{day} {rng.integers(10, 16):02d}:{rng.integers(0, 60):02d}'
    elif how < 0.94:
        when = str(CLOSE[NUMBER[day]].astimezone(NY))[:19]
    elif how < 0.96:
        d += dt.timedelta(int(rng.integers(1, 4)))
        when = f'{d} 12:00'
    else:
        when = None
    late = int(rng.choice([0, 0, 0, 0, 0, 0, 1, 1, 2, 3, -2]))
    report = None if rng.random() < 0.01 else str(d - dt.timedelta(late))
    if when is not None and when[:4] > str(f.last - 1):
        return
    word = rng.random()
    drop = 'no_sid' if word < 0.01 else 'wrong_company' if word < 0.02 else ''
    kind = rng.random()
    now = round(float(rng.normal(0.5, 0.4)), 2)
    ago = now if kind < 0.05 else round(now - float(rng.normal(0.05, 0.2)), 2)
    eps = (
        (now, ago, 'table:diluted', 'ok')
        if kind < 0.85
        else (now, ago, 'text', 'unreadable')
        if kind < 0.92
        else (None, None, None, 'unreadable')
    )
    if (when is not None and when[:10] < '2004-08-23') or (when is None and str(d) < '2004-08-23'):
        items = '7,12'
    else:
        items = str(rng.choice(['2.02', '2.02,9.01', '1.01,2.02,8.01']))
    more = {'cik': cik, 'filed': str(d), 'form': '8-K/A' if rng.random() < 0.04 else '8-K', 'items': items}
    if drop == 'no_sid':
        f.filing(None, when, report, drop=drop, category='', exchange='', eps=eps, **more)
        return
    acc = f.filing(sid, when, report, drop=drop, category=category, exchange=venue, eps=eps, **more)
    if second is not None and drop == '':
        f.filing(
            second,
            when,
            report,
            drop='other_share_class' if rng.random() < 0.5 else '',
            category=category,
            exchange=venue,
            eps=None,
            acc=acc,
            **more,
        )
