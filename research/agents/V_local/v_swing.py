"""V_local: independent check of D2_swing with pandas + statsmodels. Opens only the 22 leveraged/commodity fund files, by exact name.
Args: raw replay dir, swing_step1_data dir"""
import io, json, pathlib, pickle, sys
import numpy as np, pandas as pd, statsmodels.api as sm
R, D = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
BULL = ["UPRO","SOXL","TECL","FAS","LABU","TNA","ERX","GLD","UGL","SLV","AGQ","TMF"]
BEAR = ["SPXU","SOXS","TECS","FAZ","LABD","TZA","ERY","GLL","ZSL","TMV"]
ACC = 1276.57

# --- A. published per-trade table
P = pd.DataFrame([{**{k: r[k] for k in ("key","day","t","sym","side","entry","stop","vol","verdict","stop_v1")},
     "gross": r["ret"]["same"], "ex": r["excess"]["same"]} for r in json.loads((D/"step1.json").read_text(encoding="utf-8"))["rows"]]).set_index("key")

# --- B. own returns from the raw 5-minute bars
frames = {}
def bars(sym, w):
    assert sym in BULL + BEAR
    if (sym, w) not in frames:
        b = pd.DataFrame(json.loads((R/f"d/5m_{sym}_{w}.json").read_text()), columns=["ms","o","h","l","c","v"])
        b.index = pd.to_datetime(b.ms, unit="ms", utc=True).dt.tz_convert("America/New_York")
        frames[sym, w] = b[["o","h","l","c"]].astype(float).sort_index().between_time("09:30", "15:59")
    return frames[sym, w]
def ret(sym, t, w, lag=5):
    b = bars(sym, w); t = pd.Timestamp(t).tz_convert("America/New_York")
    x = b[(b.index >= t + pd.Timedelta(minutes=lag)) & (b.index.date == t.date())]
    return x.o.iloc[0], (x.c.iloc[-1] / x.o.iloc[0] - 1) * 100, x.index[0], x.index[-1]
own = {}
for k, r in P.iterrows():
    w = 0 if r.day < "2026-09-15" else 1
    e, g, i0, i1 = ret(r.sym, r.t, w)
    peers = [ret(q, r.t, w)[1] for q in (BULL if r.sym in BULL else BEAR) if q != r.sym]
    own[k] = (e, g, float(np.mean(peers)), len(peers))
O = pd.DataFrame(own, index=["entry2","gross2","bench2","np"]).T
P = P.join(O); P["ex2"] = P.gross2 - P.bench2
print("B. raw bars vs published, 87 trades: max gap entry %.2e gross %.2e excess %.2e" % ((P.entry-P.entry2).abs().max(), (P.gross-P.gross2).abs().max(), (P.ex-P.ex2).abs().max()))
print("   sides agree:", all((r.sym in BULL) == (r.side == "LONG") for r in P.itertuples()), "| days", P.day.nunique(), "| usable", (P.verdict != "UNAVAILABLE").sum())

# --- C. AI answers: read strictly from the raw text (one JSON object or nothing)
V = pd.DataFrame([json.loads(l) for l in (D/"verdicts.jsonl").read_text(encoding="utf-8").splitlines()])
def strict(row):
    try: j = json.loads(row.text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip())
    except json.JSONDecodeError: return pd.Series(["UNREADABLE", None])
    e = [q for q in j["reviews"] if q["symbol"].upper() == row.symbol]; assert len(e) == 1
    return pd.Series([e[0]["verdict"].upper(), e[0].get("size_pct")])
V[["mine","msize"]] = V.apply(strict, axis=1)
print("C. raw text vs stored verdict:", pd.crosstab(V.verdict, V.mine).to_string().replace("\n", "\n   "))
piv = V.pivot(index="key", columns="version", values="mine")
P = P.join(piv).join(V[V.version == "v1"].set_index("key").msize.rename("cut"))

# --- D. proposed size from the rebuilt review files (restricted unpickler)
ok = {("datetime","datetime"),("datetime","timezone"),("datetime","timedelta"),("datetime","date"),("decimal","Decimal")}
class U(pickle.Unpickler):
    def find_class(self, m, n):
        if (m, n) in ok: return super().find_class(m, n)
        raise pickle.UnpicklingError(m + n)
s0 = {}
for f in sorted((R/"reviews_rebuilt").glob("reviews_*.pkl")):
    for x in U(io.BytesIO(f.read_bytes())).load():
        sym = x["recorded"]["symbol"]
        s0[x["t"][:16] + " " + sym] = float([q for q in x["clean"]["decisions"] if q["symbol"] == sym][0]["size_pct"])
P["s0"] = pd.Series(s0); assert P.s0.notna().all()

def ct(y, days):
    """statsmodels OLS on a constant, cluster-robust by day. n/(n-1) part of its correction is removed to match g/(g-1)."""
    y = np.asarray(y, float); n = len(y)
    m = sm.OLS(y, np.ones(n)).fit(cov_type="cluster", cov_kwds={"groups": pd.factorize(np.asarray(days))[0]}, use_t=True)
    return y.mean(), m.tvalues[0], len(set(days))   # intercept only: (n-1)/(n-k) = 1, so nothing to remove
def line(name, d, y): print("   %-46s n %3d  mean %+.4f  t %+.3f  days %d  median %+.3f" % (name, len(d), *ct(y, d.day), np.median(y)))
print("D. groups")
A1, A2 = P[P.v1.isin(["APPROVE","REDUCE"])].copy(), P[P.v2.isin(["APPROVE","REDUCE","APPROVE_WARNING"]) | ((P.v2 == "REDUCE"))].copy()
print("   v1", P.v1.value_counts().to_dict(), "| v2", P.v2.value_counts().to_dict())
for n, d in (("V1", A1), ("V2", A2)):
    line(n + " excess", d, d.ex2); line(n + " gross", d, d.gross2); print("   ", n, "benchmark %+.4f" % d.bench2.mean())
A1["fin"] = np.where(A1.v1 == "REDUCE", np.minimum(A1.cut.astype(float), np.floor(np.minimum(A1.s0, 100 / A1.stop_v1.round(2)) * 100) / 100), np.floor(np.minimum(A1.s0, 100 / A1.stop_v1.round(2)) * 100) / 100)
A1["pos"] = ACC * A1.fin / 100
fee = lambda pos, px, mn=1.0, sh=.005, ex=0.: 200 * np.minimum(np.maximum(mn, sh * pos / px) + ex * pos / px, .01 * pos) / pos
A1["fee"] = fee(A1.pos, A1.entry2)
print("E. size %% of account min %.2f median %.2f mean %.2f max %.2f | USD min %.0f median %.0f mean %.0f max %.0f | fee mean %.4f median %.4f max %.3f" % (A1.fin.min(), A1.fin.median(), A1.fin.mean(), A1.fin.max(), A1.pos.min(), A1.pos.median(), A1.pos.mean(), A1.pos.max(), A1.fee.mean(), A1.fee.median(), A1.fee.max()))
line("V1 net, real size, fixed fee", A1, A1.gross2 - A1.fee); line("V1 excess - fee, real size", A1, A1.ex2 - A1.fee)
line("V1 net, flat 1.14", A1, A1.gross2 - 1.14); line("V1 net, flat 0.57", A1, A1.gross2 - .57)
f2 = fee(ACC, A1.entry2); print("   USD 1,276.57 each: fee mean %.4f, most shares %.0f, orders over 200 shares %d" % (f2.mean(), (ACC / A1.entry2).max(), (ACC / A1.entry2 > 200).sum()))
line("V1 net, USD 1,277 each", A1, A1.gross2 - f2); line("V1 excess - fee, USD 1,277 each", A1, A1.ex2 - f2); line("V1 excess - 2 x fee, USD 1,277 each", A1, A1.ex2 - 2 * f2)
W = A1.assign(q=np.floor(A1.pos / A1.entry2)); nb = W[W.q < 1]; W = W[W.q >= 1]
line("V1 net, whole shares", W, W.gross2 - fee(W.q * W.entry2, W.entry2)); print("   cannot buy one share:", [(k, round(r.pos), r.entry2) for k, r in nb.iterrows()])
print("F. thin excess: mean of day means %+.3f, t of day means %+.2f" % ((lambda m: (m.mean(), m.mean() / m.sem()))(A1.groupby("day").ex2.mean())))
bd = A1.groupby("day").ex2.sum(); print("   total %.2f, top day %s %.2f (%d trades)" % (bd.sum(), bd.idxmax(), bd.max(), (A1.day == bd.idxmax()).sum()), "| without that day:", "%+.3f t %+.2f" % ct(A1[A1.day != bd.idxmax()].ex2, A1[A1.day != bd.idxmax()].day)[:2])
z = A1[A1.sym != "SOXS"]; line("V1 excess without SOXS", z, z.ex2); print("   without best 3: %+.3f" % A1.ex2.sort_values()[:-3].mean())
print("   by day, trade count vs day mean: corr %+.2f" % A1.groupby("day").ex2.agg(["size","mean"]).corr().iloc[0,1])
# consistency: stored verdicts; the one unreadable reply counted by the last JSON object in it
b = P[P.verdict != "UNAVAILABLE"].copy(); un = b[b.orig == "UNREADABLE"]
print("G. unreadable orig replies:", list(un.index), list(un.verdict))
r = b[b.orig != "UNREADABLE"]; same = ((r.verdict == "VETO") == (r.orig == "VETO")); print("   readable: same %d of %d; without 2026-08-14 readable: %d of %d; three-way equal %d" % (same.sum(), len(r), same[r.day != "2026-08-14"].sum(), (r.day != "2026-08-14").sum(), (r.verdict == r.orig).sum()))
for k in un.index:
    t = V[(V.key == k) & (V.version == "orig")].text.iloc[0]; print("   unreadable text, verdict words in order:", [w.strip('"') for w in __import__("re").findall(r'"(?:APPROVE|REDUCE|VETO)"', t)])
p, q = (r.verdict == "VETO").mean(), (r.orig == "VETO").mean(); ch = p*q+(1-p)*(1-q); print("   readable kappa %.3f, chance %.1f" % ((same.mean()-ch)/(1-ch), ch*len(r)))
from scipy import stats
for n, t, g in (("V1", ct(A1.ex2, A1.day)[1], 20), ("V2", ct(A2.ex2, A2.day)[1], 19)): print("H.", n, "one-sided p %.4f, 5%% limit %.3f" % (stats.t.sf(t, g-1), stats.t.ppf(.95, g-1)))
