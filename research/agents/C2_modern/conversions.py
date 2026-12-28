"""Unit conversions of published pre-2021 numbers. No stock data is used."""
POS = 1280.0
print("Martineau rank coefficient x 9 ranks (rounded inputs):")
for lab, b in [("analyst 2001-05", .002), ("analyst 2006-10", -.001), ("analyst 2011-15", .0), ("analyst 2016-19", -.002)]:
    print(f"  {lab}: {b*9*100:+.1f}% decile 10 minus decile 1 over days 2-60")
c, t = 4.719, -0.031   # Kettell Table 8B col 3, % per quarter; quarter 1 = 1974Q2
def q(i):
    n = 1974*4 + 1 + (i-1); return f"{n//4}Q{n%4+1}"
i0 = -c/t
print(f"Kettell non-microcap fitted line: zero at quarter {i0:.1f} = {q(round(i0))}; fitted at {q(104)}: {c+t*104:.2f}%")
print("Gross long-leg drift on USD 1,280 (= break-even round-trip cost):")
for lab, r in [("analyst SUE top quintile, 63d, 2010-19", .0016), ("announcement-day return top quintile, 63d, 2010-19", .0065),
               ("call-text top quintile, 63d, 2010-19", .0131), ("large-cap high-SUE/CAR3 alpha 0.13%/mo x3, 1975-2012", .0039)]:
    print(f"  {lab}: {r*100:.2f}% = USD {r*POS:.2f}")
