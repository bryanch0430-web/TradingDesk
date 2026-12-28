"""Independent cost of a USD 1,280 order at the open, two routes. Prints bps per side.
A. Opening auction: Goyal-Jegadeesh-Wu (JFQA manuscript, December 2025), Table 5 model A, 2012-2021: impact = coef/100*sqrt(order/ADV). Upper limit: starts from a balanced auction.
B. Market order after 09:30: half of the effective spread, Bogousslavsky & Collin-Dufresne (2019 draft): Table 1 by size quintile, Figure 9 by 5-minute slot (large, read off the chart)."""
from math import sqrt
G={'large (above NYSE median)':(1.34,5.30,(110e6,30e6,6e6)),'small (NYSE 20-50 pct)':(1.70,9.70,(20e6,5e6,2e6)),'micro (below NYSE 20 pct)':(3.34,12.57,(5e6,2e6,.6e6))}
print('check of units: closing micro NYSE 1.82 at 1% ADV =',1.82/100*sqrt(.01)*1e4,'bps (paper text: 18.2)')
for k,(n,q,A) in G.items():
    print(f'{k:28s} 1% ADV: NYSE {n*10:.0f}, Nasdaq {(n+q)*10:.0f} |',' | '.join(f'ADV ${a/1e6:g}M: NYSE {n/100*sqrt(1280/a)*1e4:.1f}, Nasdaq {(n+q)/100*sqrt(1280/a)*1e4:.1f}' for a in A))
print('\nB. half-spread, mean over stock-days (full spread / 2)')
T={'top fifth':(6.67,8.29,5.00,4.65,4.61,4.77),'third fifth':(15.98,21.39,13.51,12.84,16.28,15.09),'bottom fifth':(62.76,96.68,52.73,62.69,69.56,70.32)}
print('           2006 2008 2010 2012 2014 2016 | 2006/avg(2010-16) 2008/avg')
for k,v in T.items():
    m=sum(v[2:])/4;print(f'{k:13s}',*(f'{x/2:.1f}' for x in v),f'| {v[0]/m:.2f} {v[1]/m:.2f}')
F={2006:(5.35,11.7,7.6,5.1),2016:(3.63,21.1,6.9,3.8)}
for y,(d,a,b,c) in F.items():print(y,f'large, median: all day {d/2:.1f} | 09:30-35 {a/2:.1f} ({a/d:.1f}x) | 09:35-40 {b/2:.1f} ({b/d:.1f}x) | 10:00-05 {c/2:.1f} ({c/d:.1f}x)')
print('\nround trip at price 50, 25 shares, Fixed fees 16.2 bps, Tiered 6.5 bps')
for lab,h in(('K large 1x',2.6),('GJW auction, large, ADV 110M Nasdaq',2.3),('09:35-40 2016 large median',3.45),('09:30-35 2016 large median',10.55),('09:30-35 2006 large median',5.85)):print(f'{lab:40s} Fixed {(16.2+2*h)/100:.2f}%  Tiered {(6.5+2*h)/100:.2f}%')
