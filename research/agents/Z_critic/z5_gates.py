"""Arithmetic only. Chance that a rule with a TRUE NET edge of m % per trade passes three filters: development t>=2, validation t>=1, holdout one-sided 5%.
Standard errors per trade from z4 (S&P 500, top 10%); the holdout is assumed as noisy as 2015-20 without Q1 2020."""
from scipy.stats import norm
import sys
s1, s2 = float(sys.argv[1]), float(sys.argv[2]); s3 = s2
print('SE', s1, s2, s3)
for m in (0, .2, .3, .5, .75, 1.0, 1.5):
    a, b, c = norm.sf(2-m/s1), norm.sf(1-m/s2), norm.sf(1.645-m/s3)
    print(f'net edge {m:.2f}%: development {a:.0%}, validation {b:.0%}, holdout {c:.0%}, all three {a*b*c:.1%}')
print('floor with unlimited trades, sd 8.9 (2005-14, 40 quarters) and 7.3 (24 quarters), 80% power:')
for r in (.01, .02, .03): print(f'  correlation {r}: {2.4865*8.9*(r/40)**.5:.2f}% and {2.4865*7.3*(r/24)**.5:.2f}%')
print('upper 95%% one-sided limit when the estimate is exactly 0: %.2f%% (2005-14), %.2f%% (2015-20), %.2f%% (both, inverse variance)' % (1.645*s1, 1.645*s2, 1.645*(1/(1/s1**2+1/s2**2))**.5))
