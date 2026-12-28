"""Round-trip cost for a USD 1,280 position, and how many trades a test needs. No price data used.
Spreads and daily volatility: Jahan-Parvar & Zikes (FEDS 2019-051) Table 4, Oct 2003 - Dec 2017.
Commissions: project RESEARCH_PLAN.md (Fixed USD 1.00 per order; Tiered USD 0.35 + about 0.10 venue fee)."""
import math
POS = 1280.0
idx = {"S&P 500": (6.069, 183.5), "S&P 400": (9.065, 206.2), "S&P 600": (19.98, 254.6)}
print("round-trip cost in % of position (commission x2 + one full effective spread)")
for k, (es, _) in idx.items():
    out = [f"{n} {200*c/POS + es*m/100:.2f}" for n, c, m in (("fixed", 1.0, 1), ("tiered", 0.45, 1), ("fixed,2x spread", 1.0, 2), ("tiered,2x spread", 0.45, 2))]
    print(f"  {k}: " + " | ".join(out))
print("\ntrades needed for a one-sided 5% test with 80% power (z=1.645+0.842), independent trades, total daily vol as SD")
for k, (_, rv) in idx.items():
    for h in (20, 40, 60):
        sd = rv / 100 * math.sqrt(h)
        print(f"  {k} hold {h}d: SD/trade {sd:4.1f}% ->", {e: math.ceil(((1.645 + 0.842) * sd / e) ** 2) for e in (0.25, 0.5, 1.0)})
print("\nsmallest mean per trade that can be detected (80% power) with N trades, S&P 400 vol, 20d")
sd = 2.062 * math.sqrt(20)
for n in (400, 800, 5000, 20000): print("  N", n, f"{2.487*sd/math.sqrt(n):.2f}%")
print("\nrough trade counts (ASSUMPTIONS: 900 stocks, 4 events a year, top 10%, each of 10 slots used twice a quarter)")
cnt = {"every signal 2005-2014": 900*4*0.10*10, "every signal 2015-2020": 900*4*0.10*6, "10 slots 2005-2014": 10*2*4*10, "10 slots 2015-2020": 10*2*4*6}
for k, n in cnt.items(): print(f"  {k}: {n:.0f} trades, smallest detectable mean {2.487*sd/math.sqrt(n):.2f}%")
print("\ngross-effect bracket, days 1-20, long leg (lower end 0 = non-microcap drift coefficient about 0 after 2005;")
print("upper end = Martineau Fig. 5 top quintile, all sizes; midpoint is a convention, not an estimate from data)")
for k, up in {"2005-2014": (1.39 + 0.40) / 2, "2015-2020": 0.42}.items():
    print(f"  {k}: 0 to {up:.2f}%, midpoint {up/2:.2f}%, net of 0.25% {up/2-0.25:+.2f}%, net of 0.60% {up/2-0.60:+.2f}%")
