"""V_local: which rule gives the proposal's 1.35% / 0.57% / USD 164? Args: raw replay dir"""
import json, math, pathlib, sys, statistics as st
R = pathlib.Path(sys.argv[1]); X = []
for f in sorted((R/"done40").glob("A_*.json")):
    j = json.loads(f.read_text(encoding="utf-8"))
    for kind in ("buys", "refused"):
        for r in j[kind]:
            v = (r["d"].get("risk_review") or {}).get("verdict")
            if v in ("APPROVE", "REDUCE"): X.append((kind, r["symbol"], r["t"], float(r["d"]["size_pct"]), float(r.get("qty") or 0), float(r.get("price") or 0), r.get("bound_by"), r.get("why")))
b = [x for x in X if x[4] > 0]
print(len(X), "approved,", len(b), "bought; not bought:", [(x[1], x[2][:10], x[3], x[7]) for x in X if x[4] == 0]); import collections; print(collections.Counter(str(x[6]) for x in b))
def f(q, v, mn, sh, ex): return 200 * min(max(mn, sh*q) + ex*q, .01*v) / v
S = {"filled whole shares (56)": [(x[4], x[4]*x[5]) for x in b], "size% x 1276.57, fractional (56)": [(12.7657*x[3]/x[5], 12.7657*x[3]) for x in b], "size% x 1276.57, whole (56)": [(q := math.floor(12.7657*x[3]/x[5]), q*x[5]) for x in b if 12.7657*x[3] >= x[5]]}
for k, s in S.items():
    print("%-34s n %d mean USD %.0f median %.0f | fixed %.3f | tiered +0.0032 %.3f  +0.0002 %.3f  no add-on %.3f | desk 0.40 %.3f" % (k, len(s), st.mean(v for _, v in s), st.median(v for _, v in s), *(st.mean(f(q, v, *a) for q, v in s) for a in ((1,.005,0),(.35,.0035,.0032),(.35,.0035,.0002),(.35,.0035,0),(.4,.0067,0)))))
g = lambda q, v: 200 * (min(max(.35, .0035*q), .01*v) + .0032*q) / v   # 1% cap on the commission only, add-ons outside the cap
s = S["size% x 1276.57, whole (56)"]; print("cap on commission only, whole shares: %.3f" % st.mean(g(q, v) for q, v in s))
f2 = lambda q, v, m: 200 * min(max(1, .005*q), .01*v) / v if m else g(q, v)
for acc in (1276.57, 2553.14): z = [(math.floor(acc*x[3]/100/p), p) for x in X for p in [x[5]] if p and math.floor(acc*x[3]/100/p)]; print("account", acc, "n", len(z), "mean USD %.0f fixed %.3f tiered %.3f" % (st.mean(q*p for q, p in z), st.mean(f2(q, q*p, 1) for q, p in z), st.mean(f2(q, q*p, 0) for q, p in z)))
# the proposal's own rule, reports/cost_plan_code/cost_plan.py lines 10 to 20: 1% cap on the commission only, then CAT, clearing, exchange a share, SEC on the sell
def side(q, v, sell, tiered):
    reg = q * 3e-6 + sell * v * 2.06e-5
    return (min(max(.35, .0035*q), .01*v) + q * (.0002 + .003) if tiered else min(max(1, .005*q), .01*v)) + reg
for acc in (1276.57,):
    z = [(math.floor(acc*x[3]/100/x[5]), x[5]) for x in b]
    for tag, t in (("fixed", 0), ("tiered", 1)): print("proposal's rule, %s: %.4f%%" % (tag, st.mean(100 * (side(q, q*p, 0, t) + side(q, q*p, 1, t)) / (q*p) for q, p in z)))
    print("USD 1,277 at the fixed rule with SEC and CAT added, price 50: %.4f%%" % (100 * (side(25, 1250, 0, 0) + side(25, 1250, 1, 0)) / 1250))
