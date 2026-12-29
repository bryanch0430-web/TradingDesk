"""Spin-offs and special dividends of surviving names that the new table still shows as price falls. Source: Yahoo's actions.
Lines of 5 dollars and 10 million a day. A day counts if its symbol has an entry in splits.parquet; day = Yahoo's ex-day."""
import t2

c = t2.con()
P2 = t2.P2.as_posix()
c.execute(f"create table y as select y, symbol, d::date d, pc, ca, cb, yc, ycp, mdv from '{(t2.OUT / 'yahoo.parquet').as_posix()}' where pc >= 5 and mdv >= 1e7 and symbol not in {tuple(t2.BAN)}")
c.execute(f"create table sp as select symbol, d::date d, exp(sum(ln(factor))) f, bool_or(action = 'value') v from '{(t2.NEW / 'splits.parquet').as_posix()}' group by all")
c.execute(f"""create table e as select y.*, x.kind, x.part from y join (
   select y, ex::date ex, 'dividend' kind, amount amt, null fac, null::double part from '{P2}/yahoo_dividends.parquet'
   union all select y, ex::date, 'spin-off or odd split', null, factor, 1 - 1 / factor from '{P2}/yahoo_splits.parquet') z on z.y = y.y and z.ex = y.d
   cross join lateral (select z.kind, coalesce(z.part, z.amt * y.cb / y.yc / y.pc) part) x where y.d < date '2021-01-01'""")
print('stock-days', c.execute("select count(*), count(distinct symbol) from y").fetchone())
r = c.execute("""select e.*, sp.f, sp.v, cb / pc - 1 step from e left join sp on sp.symbol = e.symbol and sp.d = e.d
   where not (e.symbol = 'JCI' and e.d < date '2016-09-06')""").df()
fund = {'SDS', 'TNA', 'TMV', 'ERX', 'EZA', 'EWT', 'EWP', 'EWA', 'EWD', 'EWI', 'EWM', 'EWU', 'EWK', 'EWS', 'SSO', 'SOXL', 'SOXS', 'TAN', 'OIH', 'XLF'}
n = c.execute("select count(*) from y").fetchone()[0]
nf = c.execute(f"select count(*) from y where symbol in {tuple(fund)} or symbol in (select symbol from y where false)").fetchone()[0]
for lim in [.04, .05, .07, .10, .15, .20]:
    a = r[(r.part >= lim) & (r.part < 1) & ~r.symbol.isin(fund)]
    miss = a[a.f.isna()]
    print(f'worth {lim:.0%} or more: {len(a)} days, in the table {a.f.notna().sum()}, missing {len(miss)}, per 100,000 stock-days {len(miss) / (n - nf) * 1e5:.2f}')
m = r[(r.part >= .05) & (r.part < 1) & r.f.isna() & ~r.symbol.isin(fund)].sort_values('part', ascending=False)
print(m[['symbol', 'd', 'kind', 'pc', 'cb', 'part', 'step']].round(3).to_string())
