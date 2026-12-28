"""Smallest detectable mean per trade (80% power, one-sided 5%), allowing pairwise correlation rho among trades of the same quarter.
Assumes 4 events a year, top 10%, 20-day hold. sd per trade from C3 cost_power_output.txt. rho values are assumptions."""
from math import sqrt
Z = 1.6449 + 0.8416
for name, n, sd in (("900 stocks", 900, 9.2), ("S&P 500 only", 500, 8.2)):
    for per, yrs in (("2005-14", 10), ("2015-20", 6)):
        q = n * 0.1; N = q * 4 * yrs
        print(name, "sd", sd, per, "trades", int(N), " ".join("rho %.2f: %.2f" % (r, Z * sd / sqrt(N) * sqrt(1 + (q - 1) * r)) for r in (0, .01, .02)))
