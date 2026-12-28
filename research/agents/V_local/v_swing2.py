"""V_local: D2-6 (where 0.57% comes from), D2-11 (net with the V1 stop), D2-8 recovered count, and the fee at low share prices.
Args: raw replay dir, swing_step1_data dir. Opens only the 22 fund files by exact name (through v_swing)."""
import json, pathlib, runpy, sys, io, contextlib
import numpy as np, pandas as pd
with contextlib.redirect_stdout(io.StringIO()): ns = runpy.run_path(str(pathlib.Path(__file__).with_name("v_swing.py")))
R, A1, P, ct, fee, bars, ACC = (ns[k] for k in ("R","A1","P","ct","fee","bars","ACC"))
rows = []
for f in sorted((R/"done40").glob("A_*.json")):
    j = json.loads(f.read_text(encoding="utf-8"))
    for r in j["buys"]:
        rr = (r["d"].get("risk_review") or {}).get("verdict")
        rows.append((j["day"], r["symbol"], rr, float(r["qty"] or 0), float(r["price"] or 0), float(r["d"]["size_pct"])))
B = pd.DataFrame(rows, columns="day sym rr q px size".split()); F = B[B.q > 0]; val = F.q * F.px
print("bought", len(F), "of", len(B), "| mean position USD %.1f median %.1f | mean size %% %.2f" % (val.mean(), val.median(), B["size"].mean()))
def tier(q, px, mn, sh, ex): v = q * px; return 200 * np.minimum(np.maximum(mn, sh * q) + ex * q, .01 * v) / v
for name, a in {"fixed 1.00 / 0.005": (1, .005, 0), "tiered 0.35 / 0.0035 + 0.0032": (.35, .0035, .0032), "tiered, no exchange fee (+0.0002)": (.35, .0035, .0002), "desk plan 0.40 / 0.0067": (.40, .0067, 0)}.items():
    t = tier(F.q, F.px, *a); print("  %-36s mean of trades %.3f%%  median %.3f%%  total fee / total value %.3f%%" % (name, t.mean(), t.median(), (t * val).sum() / val.sum()))
def stopped(r):
    b = bars(r.sym, 0 if r.day < "2026-09-15" else 1); t = pd.Timestamp(r.t).tz_convert("America/New_York")
    b = b[(b.index >= t + pd.Timedelta(minutes=5)) & (b.index.date == t.date())]; L = r.entry2 * (1 - max(r.stop, 1.15 * r.vol) / 100); h = b[b.l <= L]
    return r.gross2 if h.empty else (min(L, h.o.iloc[0]) / r.entry2 - 1) * 100
g = np.array([stopped(r) for r in A1.itertuples()])
print("V1 with its stop: gross %+.4f net %+.4f t %+.2f | no stop, 0.10%% spread: %+.4f" % (g.mean(), *ct(g - A1.fee, A1.day)[:2], (A1.gross2 - A1.fee).mean() - .10))
print("V1 approved is %d of the 85 usable proposals; all 85: excess %+.3f t %+.2f" % (len(A1), *ct(P[P.verdict != "UNAVAILABLE"].ex2, P[P.verdict != "UNAVAILABLE"].day)[:2]))
print("fixed-plan round trip on USD 1,280 by share price:", {p: round(float(fee(1280, p)), 3) for p in (100, 20, 10, 6.4, 5, 3, 2, 1)})
