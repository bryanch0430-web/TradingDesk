"""Compares two recomputations of the same period and lists every difference with its size.

  python compare.py TRADES_A TRADES_B DAILY_A DAILY_B [--out differences.csv]
                    [--rename-a their_name=standard_name ...] [--rename-b ...] [--key accession]

csv or parquet. Names, trades: accession, sid, cik, b_date, R_date, entry_date, exit_date,
exit_kind, ear, threshold, dv60, entry_price, exit_price, delist_loss, shares, shares_out, invested, gross,
cost, net, net_pct (percent). exit_price is the last price before the loss of a delisting, delist_loss that
loss as a share of the price: 0.55, 0.30 or 0; empty counts as 0 (section 12a, reading 35).
Standard names, daily: date, pnl, y, E, X_spy, X_ew, rf. Common other spellings are found without --rename.
A column that only one side has is reported once, not skipped silently. The columns that decide whether two
trades are identical, and net, must be on both sides: without one of them there is no verdict.

Agreement asked for in section 11: 99% of trades identical (same stock, dates, shares, prices and loss; share
of all trades of either side), net gain per trade within 0.02 points, alpha t within 0.10, total profit
within 1%.
Exit code 0 = all four hold, 1 = at least one does not. Alpha t is computed here from each daily file.
"""

import argparse
import pathlib
import sys

import numpy as np
import pandas as pd

from replica.config import MAIN_LAG
from replica.stats import newey_west

ALIASES = {
    'accession': ('accession_number', 'acc'),
    'sid': ('security', 'security_id'),
    'b_date': ('b', 'base_date'),
    'R_date': ('r', 'r_date', 'reaction_date'),
    'entry_date': ('e', 'entry', 'e_date', 'entry_day'),
    'exit_date': ('x', 'exit', 'x_date', 'exit_day'),
    'exit_kind': ('exit_reason', 'kind'),
    'threshold': ('thr', 'cutoff'),
    'dv60': ('median_dv', 'mdv', 'dv_med', 'med_dv'),
    'entry_price': ('p_in', 'entry_open', 'px_in', 'open_e'),
    'exit_price': ('p_out', 'exit_open', 'px_out'),
    'delist_loss': ('delisting_loss', 'haircut', 'loss'),
    'shares': ('shares_in', 'n_shares', 'qty'),
    'shares_out': ('exit_shares',),
    'invested': ('notional', 'cost_basis', 'dollars'),
    'gross': ('gross_pnl', 'gross_usd'),
    'cost': ('costs', 'total_cost', 'cost_usd'),
    'net': ('net_pnl', 'pnl', 'net_usd'),
    'net_pct': ('net_return_pct', 'net_ret_pct'),
    'date': ('d', 'day', 'session'),
    'E': ('e', 'exposure', 'invested_share'),
    'X_spy': ('x_spy',),
    'X_ew': ('x_ew',),
    'rf': ('riskfree', 'rf_day'),
    'y': ('ret', 'net_ret'),
    'pnl': ('net_pnl', 'net', 'pnl_usd'),
}
TRADE_EXACT = ('sid', 'cik', 'b_date', 'R_date', 'entry_date', 'exit_date', 'exit_kind', 'shares')
TRADE_NUMBERS = (
    'ear',
    'threshold',
    'dv60',
    'entry_price',
    'exit_price',
    'delist_loss',
    'shares_out',
    'invested',
    'gross',
    'cost',
    'net',
    'net_pct',
)
DAILY_NUMBERS = ('pnl', 'y', 'E', 'X_spy', 'X_ew', 'rf')
SAME = ('sid', 'entry_date', 'exit_date', 'shares', 'entry_price', 'exit_price', 'delist_loss')
COLUMNS = ('where', 'key', 'field', 'a', 'b', 'size')


def read(path: pathlib.Path, wanted: tuple[str, ...], renames: list[str]) -> pd.DataFrame:
    df = pd.read_parquet(path) if path.suffix == '.parquet' else pd.read_csv(path)
    df = df.rename(columns=dict(r.split('=', 1) for r in renames))
    out = {}
    for name in wanted:
        options = [
            name,
            *(c for o in (name, *ALIASES.get(name, ())) for c in df.columns if c.lower() == o.lower()),
        ]
        hit = next((c for c in options if c in df.columns), None)
        if hit is not None:
            out[name] = df[hit]
    got = pd.DataFrame(out)
    days = wanted[0] == 'date'
    needed = ('y', 'E', 'X_spy', 'X_ew', 'rf') if days else (*SAME, 'net')
    lost = [c for c in (wanted[0], *needed) if c not in got]
    if lost:
        raise SystemExit(f'{path.name}: no column for {lost}; it has {list(df.columns)}. Use --rename-a/-b')
    for c in got.columns:
        if c == 'date' or c.endswith('_date'):
            got[c] = pd.to_datetime(got[c]).dt.strftime('%Y-%m-%d')
    if 'delist_loss' in got:
        got['delist_loss'] = got.delist_loss.fillna(0.0)
    return got


def differs(a: pd.Series, b: pd.Series, exact: bool) -> np.ndarray:
    if exact and not (pd.api.types.is_numeric_dtype(a) and pd.api.types.is_numeric_dtype(b)):
        return (a.astype(str) != b.astype(str)).to_numpy()
    x, y = a.to_numpy(float), b.to_numpy(float)
    return ~(np.isclose(x, y, rtol=1e-6, atol=1e-9) | (np.isnan(x) & np.isnan(y)))


def field_rows(
    where: str,
    key: pd.Series,
    a: pd.DataFrame,
    b: pd.DataFrame,
    exact: tuple[str, ...],
    numbers: tuple[str, ...],
) -> list[tuple]:
    rows: list[tuple] = []
    for c in (*exact, *numbers):
        if c not in a or c not in b:
            if c in a or c in b:
                rows.append((where, '(column)', c, c in a, c in b, 'only one side has it'))
            continue
        for i in np.flatnonzero(differs(a[c], b[c], c in exact)):
            u, v = a[c].iloc[i], b[c].iloc[i]
            if c.endswith('_date'):
                size: object = f'{(pd.Timestamp(v) - pd.Timestamp(u)).days} days'
            else:
                size = (
                    v - u
                    if isinstance(u, int | float | np.number) and isinstance(v, int | float | np.number)
                    else 'text'
                )
            rows.append((where, key.iloc[i], c, u, v, size))
    return rows


def unique_key(df: pd.DataFrame, key: str, name: str) -> pd.DataFrame:
    df[key] = df[key].astype(str)
    if df[key].duplicated().any():
        raise SystemExit(f'{name}: {key} is not unique; choose another --key')
    return df.set_index(key, drop=False)


def alpha_t(d: pd.DataFrame, x: str) -> float:
    rf = (d.E * d.rf).to_numpy(float)
    return float(newey_west(d.y.to_numpy(float) - rf, d[x].to_numpy(float) - rf, MAIN_LAG).t[0])


def compare(
    ta: pd.DataFrame, tb: pd.DataFrame, da: pd.DataFrame, db: pd.DataFrame, key: str = 'accession'
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(every difference, verdict table)."""
    ta, tb = unique_key(ta.copy(), key, 'trades A'), unique_key(tb.copy(), key, 'trades B')
    both = [k for k in ta.index if k in tb.index]
    rows: list[tuple] = []
    for where, one, other in (('trade only in A', ta, tb), ('trade only in B', tb, ta)):
        for k in one.index.difference(other.index):
            rows.append(
                (where, k, 'net', *((one.net[k], None) if one is ta else (None, one.net[k])), one.net[k])
            )
    a, b = ta.loc[both], tb.loc[both]
    rows += field_rows('trade', pd.Series(both, dtype=object), a, b, TRADE_EXACT, TRADE_NUMBERS)
    same = np.ones(len(both), bool)
    for c in SAME:
        if c in a and c in b:
            same &= ~differs(a[c], b[c], c in TRADE_EXACT)
    da, db = da.set_index('date', drop=False), db.set_index('date', drop=False)
    for where, one, other in (('day only in A', da, db), ('day only in B', db, da)):
        rows += [
            (where, k, 'pnl', None, None, one.pnl[k] if 'pnl' in one else None)
            for k in one.index.difference(other.index)
        ]
    days = da.index.intersection(db.index)
    rows += field_rows('day', pd.Series(days), da.loc[days], db.loc[days], (), DAILY_NUMBERS)

    def pct(t: pd.DataFrame) -> float:
        if 'net_pct' in t:
            return float(t.net_pct.mean())
        return float((100 * t.net / (t.shares * t.entry_price)).mean())

    union = len(ta) + len(tb) - len(both)
    share = 100 * same.sum() / union if union else float('nan')
    total = (float(ta.net.sum()), float(tb.net.sum()))
    off = abs(total[1] - total[0]) / max(abs(total[0]), 1e-9) * 100
    check = [
        ('trades identical, %', len(ta), len(tb), share, '>= 99', share >= 99),
        (
            'net gain per trade, points',
            pct(ta),
            pct(tb),
            pct(tb) - pct(ta),
            'within 0.02',
            abs(pct(tb) - pct(ta)) <= 0.02,
        ),
        ('total profit, % of A', *total, off, 'within 1', off <= 1),
    ]
    for x in ('X_spy', 'X_ew'):
        u, v = alpha_t(da, x), alpha_t(db, x)
        check.append((f'alpha t against {x[2:]}', u, v, v - u, 'within 0.10', abs(v - u) <= 0.10))
    return pd.DataFrame(rows, columns=list(COLUMNS)), pd.DataFrame(
        check, columns=['check', 'a', 'b', 'difference', 'allowed', 'holds']
    )


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for n in ('trades_a', 'trades_b', 'daily_a', 'daily_b'):
        p.add_argument(n, type=pathlib.Path)
    p.add_argument('--out', type=pathlib.Path)
    p.add_argument('--rename-a', nargs='*', default=[])
    p.add_argument('--rename-b', nargs='*', default=[])
    p.add_argument('--key', default='accession')
    p.add_argument('--show', type=int, default=40, help='lines printed; the file always has all of them')
    o = p.parse_args(argv)
    names = tuple(dict.fromkeys((o.key, *TRADE_EXACT, *TRADE_NUMBERS)))
    ta, tb = read(o.trades_a, names, o.rename_a), read(o.trades_b, names, o.rename_b)
    da, db = (
        read(f, ('date', *DAILY_NUMBERS), r) for f, r in ((o.daily_a, o.rename_a), (o.daily_b, o.rename_b))
    )
    diff, check = compare(ta, tb, da, db, o.key)
    if o.out:
        diff.to_csv(o.out, index=False)
    with pd.option_context('display.width', 160, 'display.max_columns', 20, 'display.max_colwidth', 40):
        print(f'{len(diff)} differences')
        if len(diff):
            print(diff.groupby(['where', 'field']).size().to_string())
            print(diff.head(o.show).to_string(index=False))
        print(check.to_string(index=False))
    return 0 if check.holds.all() else 1


if __name__ == '__main__':
    sys.exit(main())
