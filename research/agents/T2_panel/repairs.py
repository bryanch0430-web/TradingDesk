"""Write repairs.csv: exact rows, what they hold now, what they should hold. Nothing in panel2 is changed."""
import pandas as pd

import t2

c = t2.con()
P = f"read_parquet('{(t2.OUT / 'px_*.parquet').as_posix()}')"
c.execute(f"""create table p as select symbol, sid1 sid, d::date d, pc1 * padj1 / adj1 pc, o, m0, v5, v5 * q5 k5, r30, v30, lc, c16, open_ok1 b, close_ok1 cl, mdv, flags1 f,
  (dv0 - v30 * q30) / nullif(vol0 - q30, 0) rest from {P} where pc1 >= 5 and (mdv >= 2e5 or mdv is null)""")
out = []


def put(rows, col, kind, why, status):
    out.extend((kind, status, r[0], int(r[1]), str(r[2]), col, r[3], r[4], why) for r in rows)
    print(kind, status, len(rows))


# 1. the first trade is confirmed by the half hour average (reading 28: a misprint must be far from BOTH). Only a first trade before 09:35 lies outside that average.
for t, st, w in (('m0 < 575', 'certain', 'five-minute and half-hour average within 12% and 7% of the first trade; they do not hold each other'),
                 ('m0 >= 575 and (r30 - o) * (b - o) < 0', 'likely', 'first trade after 09:35; the other trades of the half hour lie on the far side of it, not near the new value')):
    put(c.execute(f"""select symbol, sid, d, b, o from p where mdv >= 1e6 and m0 < 600 and f & 4 > 0 and b <> o and abs(ln(o / r30)) < .07 and abs(ln(o / pc)) >= .05 and {t}
      and (abs(ln(o / v5)) < .12 or v5 is null) and symbol not in ('TDS.S', 'DKNG.Z', 'FRLG', 'CELG', 'NVEE', 'APYX') and o > 1 order by d""").fetchall(), 'open_ok', 'A true opening replaced by a later price', w, st)
# 2. the first five minutes confirm the first trade, with at least 1 million dollars, both far from the last close on the same side
put(c.execute("""select symbol, sid, d, b, o from p where mdv >= 1e6 and m0 < 600 and f & 4 > 0 and b <> o and abs(ln(o / r30)) >= .07 and abs(ln(o / v5)) < .07 and k5 >= 1e6
  and ln(v5 / pc) * ln(o / pc) > 0 and abs(ln(v5 / pc)) >= .05 and o < 900 and symbol <> 'PSTV' and abs(ln(o / pc)) > abs(ln(b / pc)) and abs(ln(v5 / r30)) < .6 order by d""").fetchall(), 'open_ok', 'B true opening replaced by a later price',
    'first five minutes (1 million dollars and more) trade within 7% of the first trade', 'likely')
for x, st, w in (('AIG 2008-09-16', 'certain', '48 million shares in five minutes at 1.63; Yahoo opening 1.865'), ('PSTV 2019-09-23', 'certain', '355,000 shares in five minutes at 15.30, 1.0 million at 13.25 until 10:00'), ('AIG.PRA 2008-09-16', 'likely', '84,000 shares in the first five minutes at 4.01'), ('CARV 2020-06-30', 'likely', '1.08 million shares in five minutes at 13.52'),
                 ('ZEUS 2015-08-06', 'likely', '26,633 shares in five minutes at 7.23'), ('C.PRI 2009-07-22', 'likely', '9,500 shares in five minutes at 18.78')):
    put(c.execute('select symbol, sid, d, b, o from p where symbol = ? and d = ?::date', x.split()).fetchall(), 'open_ok', 'B true opening replaced by a later price', w, st)
# 3. odd first print put back: 7% and more from everything, while the five minutes and the half hour stay within 3% of the last close
put(c.execute("""select symbol, sid, d, b, r30 from p where mdv >= 1e6 and m0 < 600 and b = o and abs(ln(o / pc)) > .07 and abs(ln(o / r30)) > .07 and abs(ln(v5 / pc)) < .03 and abs(ln(r30 / pc)) < .03
  order by d""").fetchall(), 'open_ok', 'C odd first print used as the opening', 'more than 7% from the last close, the first five minutes and the half hour; should_be is the average 09:35-10:00 of reading 28; Yahoo often shows the same print',
    'rule decision (reading 28)')
# 4. average that holds a second misprint
put(c.execute("""select symbol, sid, d, b, case when abs(ln(v5 / rest)) < abs(ln(b / rest)) then v5 else rest end from p where mdv >= 1e6 and m0 < 600 and f & 4 > 0 and b <> o and
  (symbol, d) in (('RTN', date '2005-02-14'), ('XLI', date '2004-08-03'), ('AYE', date '2004-03-23'), ('EPP', date '2006-09-14'), ('VT', date '2008-09-19'),
  ('JKJ', date '2008-09-19'), ('SDS', date '2006-09-11'), ('MGK', date '2008-09-19'), ('VXF', date '2008-09-19'))""").fetchall(), 'open_ok', 'D average 09:35-10:00 holds another misprint',
    'nearer of five-minute average and average after 10:00', 'certain')
# 5. false 16:00 prints
yes = """HCA 2015-08-24,PFE 2007-03-07,SLM 2010-04-01,LNC 2008-10-14,XLB 2005-07-19,SLM 2020-04-01,HST 2008-12-30,GNW 2011-07-28,BAX 2012-04-17,UIS 2020-03-25,MTD 2012-06-27,HBAN 2008-10-06,L 2008-10-08,
FHN 2008-09-22,NKTR 2020-04-01"""
more = """SWI 2015-01-29,ACIW 2007-07-25,BCR 2009-02-19,GHL 2009-07-30,CAL 2005-09-20,APPB 2004-11-16,IVW 2005-08-26,GPM 2006-01-30,WEX 2013-10-22"""
for s, why, st in ((yes, 'last regular trade; Yahoo agrees with it', 'certain'), (more, 'last regular trade; next opening agrees with it', 'likely')):
    k = ' or '.join("(symbol = '{}' and d = date '{}')".format(*x.split()) for x in s.replace('\n', '').split(','))
    put(c.execute(f'select symbol, sid, d, cl, lc from p where {k} order by d').fetchall(), 'close_ok', 'E false 16:00 print', why, st)
put(c.execute("select symbol, sid, d, cl, null from p where symbol = 'WM.PRR' and d = date '2008-09-26'").fetchall(), 'close_ok', 'E false close', 'last close carried although real trades ran at 1.00 to 1.39', 'certain')
for s, d, v in (('CRF', '2004-08-12', 16.95), ('HWG', '2006-02-27', 141.97), ('PFA', '2007-06-20', 25.65), ('URE', '2007-08-17', 42.53), ('FXM', '2007-12-24', 92.83), ('DDP', '2008-10-06', 32.06),
                ('GVT', '2009-05-05', 26.05), ('SSW.PRC', '2011-04-25', 28.35), ('DBEF', '2012-07-16', 21.98)):
    put(c.execute('select symbol, sid, d, cl, ?::double from p where symbol = ? and d = ?::date', [v, s, d]).fetchall(), 'close_ok', 'E false 16:00 print', 'last sound price of the day; line of 0.2-1 million a day; next day agrees', 'likely')
put(c.execute("select symbol, sid, d, b, null from p where symbol = 'GVT' and d = date '2009-05-05'").fetchall(), 'open_ok', 'E false 16:00 print', 'the false close was also used as the opening; no sound opening', 'likely')
# 6. splits
out.append(('F split that never happened', 'certain', 'BSC', 971, '2008-03-24', 'splits.factor and adj', 0.5, 1, 'higher bid by JPMorgan; last close 5.96, open 9.93; no split'))
out.append(('F special dividend booked as a share split', 'likely', 'TG', 6732, '2020-12-21', 'splits.factor, action and adj', 1.5, 1.4597, 'special dividend of 5.97 (from memory); last close 20.45, opening 14.01; value factor, no split'))
for s, sid, d, f, w, st in (
        ('PXF', 15679, '2007-11-23', .2, 'prints near 400; level 49.81 before, 49.66 after', 'certain'), ('BXDC', 21304, '2010-02-10', .25, 'prints near 399; level 70.90 before, 69.71 after', 'certain'),
        ('CFU', 19758, '2010-03-16', 2, 'false close 26.08 the day before; level 13.04 before, 12.97 after; also in hand/shares.csv', 'certain'), ('AWTM', 45838, '2019-04-15', 2, 'one print 25.33; level 50.26 before, 50.25 after', 'certain'),
        ('BGI', 19216, '2008-11-28', .5, '200 shares at 20.78; level 10.39 before, 10.72 after', 'certain'), ('SRRR', 8600, '2007-03-16', 1.5, '200 shares at 9.12; level 12.90 before, 12.75 after', 'certain'),
        ('BELF.A', 747, '2016-01-14', 1.5, '700 shares at 9.69; level 13.72 before, 12.66 and 13.13 after; BELF.B has no split', 'certain'), ('EGK', 17978, '2008-10-14', .5, 'close 11.24; level 4.94 before, 5.55 after', 'certain'),
        ('MLPZ', 40203, '2020-03-19', .5, 'crash of March 2020, no reverse split known', 'likely'), ('CYDS', 12509, '2008-01-22', .5, 'penny stock; level 0.45 to 0.57 before, 0.57 to 0.74 after', 'likely'),
        ('CHNL', 1317, '2008-10-02', .5, 'penny stock; level 0.35 to 0.44 before, 0.40 after', 'likely'), ('CAPB', 12032, '2008-12-01', .5, 'penny stock; level 0.51 before, 0.53 to 0.90 after', 'likely'),
        ('OVRL', 5203, '2008-11-25', .5, 'penny stock; level 0.20 to 0.27 before, 0.29 after', 'likely'), ('LIBH.B', 8886, '2004-05-21', 1.5, 'class A fell by 40% the same day without a split: a fall on news', 'likely')):
    out.append(('F split that never happened', st, s, sid, d, 'splits.factor and adj', f, 1, w))
for s, sid, d, f, w, st in (
        ('CTHR', 1678, '2006-01-31', 1.25, '5 for 4; 18.81 to 15.40; from memory and the price step, look up the filing', 'likely'), ('TWI', 6983, '2008-08-18', 1.25, '5 for 4; 39.56 to 31.29; from memory and the price step, look up the filing', 'likely'),
        ('JOSB', 3709, '2004-08-19', 1.25, '5 for 4; 34.19 to 28.00; from memory and the price step, look up the filing', 'likely'), ('LPHI', 4051, '2007-09-28', 1.25, '5 for 4; 39.33 to 32.50; from memory and the price step, look up the filing', 'likely'),
        ('AIV', 245, '2020-12-01', 0.80762, 'reverse split; 30.35 to 37.83; Yahoo 0.807', 'certain'), ('CINF', 1352, '2004-04-28', 1.05, '5% stock dividend; Yahoo', 'likely'),
        ('CINF', 1352, '2005-04-04', 1.05, '5% stock dividend; Yahoo', 'likely'), ('ITU', 3593, '2008-06-10', 1.25, 'bonus shares; 28.16 to 22.11', 'likely'),
        ('WIT', 7427, '2019-03-15', 1.333333, 'bonus one for three; 5.28 to 4.10', 'likely'), ('BBD', 676, '2015-03-27', 1.2, 'bonus shares; 11.05 to 9.00', 'likely'),
        ('BBD', 676, '2019-04-01', 1.2, 'bonus shares; 10.91 to 9.34', 'likely'), ('CIG', 1344, '2009-05-14', None, 'bonus shares; 15.93 to 12.64; factor to look up', 'likely'),
        ('CIG', 1344, '2012-05-14', 1.25, 'bonus shares; 23.30 to 18.30', 'likely')):
    out.append(('G missed share split', st, s, sid, d, 'splits.factor and adj', 1, f, w))
# 7. company number and link
out.append(('H wrong company number', 'certain', 'DWDP', 1976, '2017-09-01', 'cik_periods 2017-09-01 to 2019-04-01', 29915, 1666700, 'DowDuPont filed under 1666700; 29915 is the subsidiary Dow Chemical'))
out.append(('I two companies in one line', 'certain', 'DISC.B', 7348, '2011-06-08', 'sid and cik', 'line of WBD (Wimm-Bill-Dann)', 'new sid from this day, cik 1437107', 'WBD ended 2011-05-27 at 33.79; Discovery class B begins at 40.92; the other lines with these letters carry 1437107 in cik_periods'))
# 8. value factor that rests on an odd first print
v = pd.read_csv(t2.OUT / 'value_days.csv')
c.register('v', v)
put(c.execute(f"""select v.symbol, p.sid1, p.d::date, p.adj1 / p.padj1, p.adj1 / p.padj1 * p.open_ok1 / p.r30 from {P} p join v on v.symbol = p.symbol and v.d::date = p.d::date
  where p.mdv >= 1e6 and abs(ln(p.open_ok1 / p.r30)) > .05 and (abs(ln(p.v5 / p.r30)) < .04 or v.symbol in ('LMCA', 'LMCK', 'CKH', 'BWXT')) order by abs(ln(p.open_ok1 / p.r30)) desc""").fetchall(), 'splits.factor, adj, open_ok', 'J value factor rests on an odd first print',
    'opening should then be the half-hour average', 'rule decision (reading 29)')
# 9. distributions left as falls
for x in """TKR 2014-07-01,YUM 2016-11-01,DHR 2016-07-05,CAG 2016-11-10,HSIC 2019-02-08,HPE 2017-09-01,XRX 2017-01-03,WMB 2012-01-03,ASH 2005-07-01,DOV 2014-03-03,MS 2007-07-02,AIG 2011-01-20,AYI 2007-11-01,CNX 2017-11-29,
FTV 2020-10-09,APTV 2017-12-05,AIV 2008-07-24,AIV 2008-10-23,AIV 2008-12-24,AIV 2020-11-03,LYB 2011-11-22,MUR 2013-09-03,DXC 2018-06-01,FMC 2019-03-04,AXP 2005-10-03,OKE 2014-02-03,ADP 2014-10-01,MAS 2015-07-01,
MET 2017-08-07,IRM 2012-10-18,JCI 2016-10-31,DRI 2015-11-10,MOT 2004-12-03,MSFT 2004-11-15,CVC 2011-07-01,CVC 2010-02-10,ASD 2007-08-01,FNF 2017-10-02,BEAV 2014-12-17,CKH 2013-02-01,SHLD 2014-04-07,FRO 2004-06-17,PDLI 2009-11-27,
USG 2006-07-03,LGND 2007-04-03,TNS 2007-04-13,TSS 2007-12-19,VMW 2018-12-31,AOL 2012-12-03,AWI 2012-03-30,EGL 2015-02-27,HCC 2018-04-12,NE 2014-08-04,GFI 2013-02-21,NCT 2014-02-14,NRGY 2012-09-17,IRWD 2019-04-02,PUK 2019-11-01,
GSB 2019-12-06,USMO 2006-06-28,FUR 2014-12-31,CUZ 2004-11-19,NYRT 2017-11-29,SLE 2006-09-06,DISH 2008-01-02""".replace('\n', '').split(','):
    s, d = x.split()
    r = c.execute(f"select sid1, round(pc1 * padj1 / adj1 / open_ok1, 4), adj1 / padj1, pc1, open_ok1 from {P} where symbol = ? and d = ?::date", [s, d]).fetchall()
    if not r:
        print('NOT FOUND', x)
        continue
    sid, f, now, pc, o = r[0]
    out.append(('K spin-off or special dividend left as a fall', 'rule decision (reading 29)', s, sid, d, 'splits.factor and adj', now, f, f'last close {pc:g}, opening {o:g}; day from Yahoo or memory, not from a filing'))
d = pd.DataFrame(out, columns='kind status symbol sid d column now should_be reason'.split())
d.to_csv(t2.OUT / 'repairs.csv', index=False)
print(d.groupby(['kind', 'status']).size().to_string())
