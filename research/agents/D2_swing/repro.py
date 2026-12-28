"""Independent recalculation of the swing step 1 numbers (own code, standard library only, reads only).

Inputs : done40/A_*.json          the recorded proposals (time, symbol, stop, original verdict)
         d/5m_<SYM>_<w>.json      raw 5-minute bars, opened for the 22 funds of pool A only
         d/daily.json             daily bars; the text of the 22 funds is cut out, other symbols are never parsed
         reviews_rebuilt/*.pkl    proposed size (size_pct) that the reviewer saw, and the 20-day volatility in its data
         verdicts.jsonl           raw text of the 255 AI re-reviews (own parser; the stored `verdict` field is only compared)
         step1.json               published per-trade table, used at the end for comparison only
Nothing of reports/swing_code, reports/pipeline_replay_code or event_desk is imported.
Usage: python -I repro.py <raw dir> <swing reports dir> <out dir>"""
import bisect, collections, csv, datetime as dt, hashlib, io, json, math, pathlib, pickle, random, statistics as st, sys
from zoneinfo import ZoneInfo

raw, rep, out = map(pathlib.Path, sys.argv[1:4])
NY, UTC = ZoneInfo("America/New_York"), dt.timezone.utc
LONG = "UPRO SOXL TECL FAS LABU TNA ERX GLD UGL SLV AGQ TMF".split()
SHORT = "SPXU SOXS TECS FAZ LABD TZA ERY GLL ZSL TMV".split()
SIDE = dict.fromkeys(LONG, "LONG") | dict.fromkeys(SHORT, "SHORT")
WINDOW = [("2026-07-13", "2026-08-25"), ("2026-10-16", "2026-12-01")]
ACCOUNT = 1276.57  # USD, the HK$10,000 practice account


# ---------- inputs
class Plain(pickle.Unpickler):
    def find_class(self, module, name):
        if (module, name) in {("datetime", "datetime"), ("datetime", "timezone"), ("datetime", "timedelta"), ("datetime", "date"), ("decimal", "Decimal"), ("builtins", "set"), ("collections", "OrderedDict")}:
            return super().find_class(module, name)
        raise pickle.UnpicklingError(f"refused {module}.{name}")


text = (raw / "d/daily.json").read_text()
closes = {}
for s in SIDE:
    i = text.index(f'"{s}": [') + len(s) + 4
    closes[s] = [(r[0], float(r[4])) for r in json.JSONDecoder().raw_decode(text, i)[0]]
del text

bars = {}


def day_bars(sym, day):
    """Regular-session bars of one day: [(start, open, high, low, close)]. No early close falls inside the 22 days used."""
    assert sym in SIDE
    w = next(i for i, (a, z) in enumerate(WINDOW) if a <= day <= z)
    if (sym, w) not in bars:
        by = collections.defaultdict(list)
        for ms, o, h, l, c, _ in json.loads((raw / f"d/5m_{sym}_{w}.json").read_text()):
            t = dt.datetime.fromtimestamp(ms / 1000, UTC)
            n = t.astimezone(NY)
            if dt.time(9, 30) <= n.time() < dt.time(16, 0):
                by[n.date().isoformat()].append((t, float(o), float(h), float(l), float(c)))
        bars[sym, w] = {k: sorted(v) for k, v in by.items()}
    return bars[sym, w][day]


def same_day(sym, t, day, delay=5):
    b = day_bars(sym, day)
    k = next(i for i, x in enumerate(b) if x[0] >= t + dt.timedelta(minutes=delay))
    return b[k], b[k:]


# ---------- trades
trades, problems = [], []
review = {}
for f in sorted((raw / "reviews_rebuilt").glob("reviews_*.pkl")):
    for x in Plain(io.BytesIO(f.read_bytes())).load():
        review[x["t"], x["recorded"]["symbol"]] = x
for f in sorted((raw / "done40").glob("A_*.json")):
    j = json.loads(f.read_text(encoding="utf-8"))
    for r in [*j["buys"], *j["refused"]]:
        d, t, sym = r["d"], dt.datetime.fromisoformat(r["t"]), r["symbol"]
        if not d.get("risk_review"):
            problems.append((r["t"], sym, r.get("why")))
            continue
        x = review[r["t"], sym]
        prop = next(q for q in x["clean"]["decisions"] if q["symbol"] == sym and q["action"] == "BUY")
        first, rest = same_day(sym, t, j["day"])
        g = rest[-1][4] / first[1] - 1
        peers = {}
        late = 0
        for q in (LONG if SIDE[sym] == "LONG" else SHORT):
            if q != sym:
                a, b = same_day(q, t, j["day"])
                late += a[0] != first[0]
                peers[q] = (b[-1][4] / a[1] - 1) * 100
        prev = [c for dd, c in closes[sym] if dd < j["day"]][-21:]
        vol_daily = st.stdev(b / a - 1 for a, b in zip(prev, prev[1:])) * 100
        vol_ctx = float(next(q["ann_vol_pct"] for q in x["context"]["target_stats"]["etfs"] if q["symbol"] == sym)) / 252**0.5
        own = float(d["stop_pct"])
        stop1 = round(max(own, 1.15 * vol_ctx), 2)
        size0 = float(prop["size_pct"])
        size1 = math.floor(min(size0, 100 / stop1) * 100) / 100
        trades.append({
            "key": f"{r['t'][:16]} {sym}", "day": j["day"], "t": t, "sym": sym, "side": SIDE[sym], "orig": d["risk_review"]["verdict"], "days": d["holding_days"],
            "entry": first[1], "fill": float(r["price"]) if r.get("price") else None, "gross": g * 100, "bench": st.mean(peers.values()), "peers": len(peers), "peer_late": late,
            "excess": g * 100 - st.mean(peers.values()), "last_bar": rest[-1][0].astimezone(NY).strftime("%H:%M"),
            "bench3x": st.mean(v for q, v in peers.items() if q not in ("GLD", "SLV")), "spy": None,
            "stop0": own, "stop1": stop1, "vol": vol_daily, "vol_ctx": vol_ctx, "size0": size0, "size1": size1, "low": min(q[3] for q in rest), "path": rest,
            "system": x.get("system"), "user": x.get("user"), "qty": r.get("qty"), "size_after": float(d["size_pct"]),
        })
print("proposals", len(trades), "days", len({r["day"] for r in trades}), "original verdicts", dict(collections.Counter(r["orig"] for r in trades)), "| without review", problems)
print("planned holding days", dict(collections.Counter(r["days"] for r in trades)), "| last bar", dict(collections.Counter(r["last_bar"] for r in trades)), "| trades with a peer entering on another bar", sum(r["peer_late"] > 0 for r in trades), "| peers", dict(collections.Counter((r["side"], r["peers"]) for r in trades)))
f = [abs(r["entry"] - r["fill"]) for r in trades if r["fill"]]
print("entry equals the simulated fill on file:", sum(x < 1e-6 for x in f), "of", len(f), "max gap", max(f))
print("20-day vol: own from daily bars vs number in the reviewer's data, max gap", round(max(abs(r["vol"] - r["vol_ctx"]) for r in trades), 4), "points; V1 stop would differ by at most", round(max(abs(r["stop1"] - max(r["stop0"], 1.15 * r["vol"])) for r in trades), 3))


# ---------- the AI answers, parsed from the raw text
def objects(s):
    i, got = 0, []
    while (i := s.find("{", i)) >= 0:
        try:
            o, i = json.JSONDecoder().raw_decode(s, i)
            got.append(o)
        except json.JSONDecodeError:
            i += 1
    return [o for o in got if isinstance(o, dict) and "reviews" in o]


HARD = {"WIDE_SPREAD", "MAJOR_EVENT", "POSITION_LIMIT", "NOT_IN_POOL"}
lines = [json.loads(x) for x in (rep / "swing_step1_data/verdicts.jsonl").read_text(encoding="utf-8").splitlines()]
ans, mism = collections.defaultdict(dict), []
for a in lines:
    try:
        whole = json.loads(a["text"].strip())
        strict = True
    except json.JSONDecodeError:
        whole, strict = objects(a["text"])[-1], False
    e = next(q for q in whole["reviews"] if q["symbol"].upper() == a["symbol"])
    v = e["verdict"].upper()
    if a["version"] == "v2" and v != "APPROVE" and not (v == "VETO" and e.get("rule") in HARD):
        v = "WARN"
    ans[a["key"]][a["version"]] = {"v": v, "size": e.get("size_pct"), "rule": e.get("rule"), "strict": strict, "why": e.get("reason", "")}
    if strict and v.replace("WARN", "APPROVE_WARNING") != a["verdict"] or (not strict) != (a["verdict"] == "UNAVAILABLE"):
        mism.append((a["key"], a["version"], v, a["verdict"]))
print("\nAI answers", len(lines), "models", {tuple(a["models"]) for a in lines}, "| my reading differs from the stored verdict:", mism, "| duplicates", len(lines) - len({(a["key"], a["version"]) for a in lines}))
base = [r for r in trades if r["orig"] != "UNAVAILABLE"]
assert {r["key"] for r in base} == set(ans)
for r in base:
    r["ai"] = ans[r["key"]]


# ---------- statistics
def cl(pairs):
    """mean, t with days as clusters (g/(g-1) correction), days"""
    n = len(pairs)
    m = sum(x for _, x in pairs) / n
    s = collections.defaultdict(float)
    for d, x in pairs:
        s[d] += x - m
    g = len(s)
    se = math.sqrt(g / (g - 1) * sum(v * v for v in s.values())) / n
    return m, m / se, g


def day_t(pairs):
    s = collections.defaultdict(list)
    for d, x in pairs:
        s[d].append(x)
    v = [st.mean(x) for x in s.values()]
    return st.mean(v), st.mean(v) / (st.stdev(v) / len(v) ** 0.5)


def boot(pairs, n=20000):
    """share of day-resampled means at or below 0"""
    s = collections.defaultdict(list)
    for d, x in pairs:
        s[d].append(x)
    v = [(sum(x), len(x)) for x in s.values()]
    rnd, bad = random.Random(7), 0
    for _ in range(n):
        p = rnd.choices(v, k=len(v))
        bad += sum(a for a, _ in p) / sum(b for _, b in p) <= 0
    return bad / n


def col(rows, k):
    return [(r["day"], r[k]) for r in rows]


def group(v, keep=lambda r: True, read=False):
    ok, no = [], []
    for r in base:
        a = r["ai"][v]
        if keep(r) and (read or a["strict"]):
            (no if a["v"] == "VETO" else ok).append(r)
    return ok, no


print("\nGROUPS: same-day close, no stop, no cost, % per trade, equal weight per trade")
print(f"{'group':34}{'n':>4}{'days':>5}{'gross':>9}{'t':>7}{'median':>8}{'bench':>8}{'excess':>8}{'t':>7}{'t day means':>12}{'boot p':>8}{'plain t':>8}")
result = {}


def show(name, rows):
    if len(rows) < 2:
        return
    g, tg, days = cl(col(rows, "gross"))
    e, te, _ = cl(col(rows, "excess"))
    b = st.mean(r["bench"] for r in rows)
    ex = [r["excess"] for r in rows]
    result[name] = dict(n=len(rows), days=days, gross=g, gross_t=tg, median=st.median(r["gross"] for r in rows), bench=b, excess=e, excess_t=te)
    assert abs(g - b - e) < 1e-9
    print(f"{name:34}{len(rows):4}{days:5}{g:+9.4f}{tg:+7.2f}{st.median(r['gross'] for r in rows):+8.3f}{b:+8.3f}{e:+8.3f}{te:+7.2f}{day_t(col(rows, 'excess'))[1]:+12.2f}{boot(col(rows, 'excess'), 4000):8.3f}{st.mean(ex) / (st.stdev(ex) / len(ex) ** 0.5):+8.2f}")


show("all 85", base)
show("original approved", [r for r in base if r["orig"] != "VETO"])
show("original refused", [r for r in base if r["orig"] == "VETO"])
for v in ("orig", "v1", "v2"):
    for tag, kw in (("", {}), (" recovered replies", {"read": True}), (" without SOXS", {"keep": lambda r: r["sym"] != "SOXS"})):
        a, n = group(v, **kw)
        show(f"{v} approved{tag}", a)
        show(f"{v} refused{tag}", n)
v1, v1no = group("v1")
v2, v2no = group("v2")
print("V1 refused", [(r["key"], r["ai"]["v1"]["why"][:90]) for r in v1no])
print("V2 refused", [(r["key"], r["ai"]["v2"]["rule"], r["ai"]["v2"]["why"][:60]) for r in v2no])

def gap(a, b):
    """mean(a) - mean(b) and its t, days as clusters, two-group regression correction"""
    s, n = collections.defaultdict(float), len(a) + len(b)
    ma, mb = st.mean(x for _, x in a), st.mean(x for _, x in b)
    for rows, m, k in ((a, ma, len(a)), (b, mb, -len(b))):
        for d, x in rows:
            s[d] += (x - m) / k
    g = len(s)
    return ma - mb, (ma - mb) / math.sqrt(g / (g - 1) * (n - 1) / (n - 2) * sum(v * v for v in s.values()))


print("\napproved minus refused, excess, and t:")
for name, (a, b) in {"original": ([r for r in base if r["orig"] != "VETO"], [r for r in base if r["orig"] == "VETO"]), "asked again": group("orig"),
                     "original without SOXS": ([r for r in base if r["orig"] != "VETO" and r["sym"] != "SOXS"], [r for r in base if r["orig"] == "VETO" and r["sym"] != "SOXS"]),
                     "asked again without SOXS": group("orig", lambda r: r["sym"] != "SOXS"), "v1": (v1, v1no), "v2": (v2, v2no)}.items():
    print("  ", name, "%+.2f t %+.2f" % gap(col(a, "excess"), col(b, "excess")))
by = collections.defaultdict(list)
for r in v1:
    by[r["day"]].append(r["excess"])
tot = sum(r["excess"] for r in v1)
print("V1 excess by day (trades, sum of excess, % points):", {d: (len(v), round(sum(v), 2)) for d, v in by.items()}, "total", round(tot, 2), "| mean of the day means", round(st.mean(st.mean(v) for v in by.values()), 3))
x = sorted((r["excess"] for r in v1), reverse=True)
print("V1 excess median", round(st.median(x), 3), "| share above 0", f"{sum(q > 0 for q in x) / len(x):.0%}", "| without the best 3 trades", round(st.mean(x[3:]), 3), "| by side", {s: (len(v), round(st.mean(v), 3)) for s in ("LONG", "SHORT") if (v := [r["excess"] for r in v1 if r["side"] == s])})
# gate under other choices
for name, rows in (("v1", v1), ("v2", v2)):
    dd = sorted({r["day"] for r in rows})
    ts = [cl([p for p in col(rows, "excess") if p[0] != d])[1] for d in dd]
    print(name, "leave one day out: t between", round(min(ts), 2), "and", round(max(ts), 2), "| days whose removal gives t>=1.65:", sum(x >= 1.65 for x in ts), "of", len(ts), "| t>=1.73:", sum(x >= 1.73 for x in ts))
    alt = [(r["day"], r["gross"] - r["bench3x"]) for r in rows]
    print(name, "benchmark without GLD and SLV: excess %+.3f t %+.2f" % cl(alt)[:2])

# ---------- costs at stated position sizes
print("\nCOSTS AND NET for V1 approved (79). Position = what one BUY is worth in USD.")


def fee_pct(pos, px, minimum=1.0, share=0.005, extra=0.0):
    """round trip commission in % of the position; one order = max(minimum, per share), never above 1% of the order"""
    n = pos / px
    return 200 * min(max(minimum, share * n) + extra * n, 0.01 * pos) / pos


badsize = []
for r in base:
    for v in ("v1", "orig"):
        a = r["ai"][v]
        full = r["size1"] if v == "v1" else r["size0"]
        if a["v"] == "REDUCE":
            if not a["size"] or not 0 < float(a["size"]) < full:
                badsize.append((r["key"], v, full, a["size"]))
            r[f"final_{v}"] = min(full, float(a["size"]))
        else:
            r[f"final_{v}"] = full
    r["pos"] = ACCOUNT * r["final_v1"] / 100
    r["qty1"] = math.floor(r["pos"] / r["entry"])
    r["pos_whole"] = r["qty1"] * r["entry"]
    r["fee_real"] = fee_pct(r["pos"], r["entry"])
print("REDUCE answers whose size is not strictly below the proposed size:", badsize)


def costline(name, rows, f, note=""):
    net = [(r["day"], r["gross"] - f(r)) for r in rows]
    nx = [(r["day"], r["excess"] - f(r)) for r in rows]
    m, t, _ = cl(net)
    c = st.mean(f(r) for r in rows)
    print(f"{name:52}{len(rows):4} gross {st.mean(r['gross'] for r in rows):+.4f} cost {c:.4f} net {m:+.4f} t {t:+.2f} median {st.median(x for _, x in net):+.3f} | excess minus cost {cl(nx)[0]:+.4f} t {cl(nx)[1]:+.2f} {note}")
    result[name] = dict(n=len(rows), cost=c, net=m, net_t=t, net_excess=cl(nx)[0])


costline("flat 0.57% (tiered fee at about USD 164)", v1, lambda r: 0.57)
costline("flat 0.57% doubled = 1.14%", v1, lambda r: 1.14)
costline("actual size, fixed fee, fractional shares", v1, lambda r: r["fee_real"])
can = [r for r in v1 if r["qty1"] >= 1]
costline("actual size, fixed fee, whole shares", can, lambda r: fee_pct(r["pos_whole"], r["entry"]))
costline("same 79, fixed fee, only trades that can buy 1", can, lambda r: r["fee_real"])
costline("actual size, tiered 0.40 min + 0.0067/share", v1, lambda r: fee_pct(r["pos"], r["entry"], 0.40, 0.0067))
for p in (164, 319, ACCOUNT, 2 * ACCOUNT):
    costline(f"every position USD {p:.0f}, fixed fee", v1, lambda r: fee_pct(p, r["entry"]))
costline(f"every position USD {ACCOUNT:.0f}, tiered", v1, lambda r: fee_pct(ACCOUNT, r["entry"], 0.40, 0.0067))
costline(f"every position USD {ACCOUNT:.0f}, fixed + 0.10% spread", v1, lambda r: fee_pct(ACCOUNT, r["entry"]) + 0.10)
costline("actual size, fixed fee + 0.10% spread", v1, lambda r: r["fee_real"] + 0.10)
costline("V2 (no size cut): size1, fixed fee", v2, lambda r: fee_pct(ACCOUNT * r["size1"] / 100, r["entry"]))
s = sorted(r["final_v1"] for r in v1)
p = sorted(r["pos"] for r in v1)
print("V1 final size, % of account: min", s[0], "median", st.median(s), "mean", round(st.mean(s), 2), "max", s[-1], "| USD min %.0f median %.0f mean %.0f max %.0f" % (p[0], st.median(p), st.mean(p), p[-1]), "| HKD at 7.8334: median %.0f max %.0f" % (st.median(p) * 10000 / ACCOUNT, p[-1] * 10000 / ACCOUNT))
print("fee, %% of position: min %.3f median %.3f mean %.4f max %.3f" % (min(r["fee_real"] for r in v1), st.median(r["fee_real"] for r in v1), st.mean(r["fee_real"] for r in v1), max(r["fee_real"] for r in v1)), "| positions under USD 100 (1% cap binds):", sum(r["pos"] < 100 for r in v1), "| BUYs that cannot buy one whole share:", [(r["key"], round(r["pos"]), r["entry"]) for r in v1 if r["qty1"] < 1])
usd = sum(r["pos"] * r["gross"] / 100 for r in v1)
fees = sum(r["pos"] * r["fee_real"] / 100 for r in v1)
tot = sum(r["pos"] for r in v1)
print(f"in dollars, 79 trades, actual size: gross {usd:+.2f} fees {fees:.2f} net {usd - fees:+.2f} on USD {tot:.0f} bought = {usd / tot * 100:+.3f}% gross {-fees / tot * 100:+.3f}% fees {(usd - fees) / tot * 100:+.3f}% net (dollar-weighted)")
print("original 59 approved: mean of pos (whole shares) that could buy:", round(st.mean(r["qty"] * r["entry"] for r in trades if r["orig"] in ("APPROVE", "REDUCE") and r.get("qty")), 1), "n", sum(1 for r in trades if r["orig"] in ("APPROVE", "REDUCE") and r.get("qty")))


done = [r for r in trades if r["orig"] in ("APPROVE", "REDUCE") and r.get("qty")]
for tag, mi, sh, ex in (("fixed", 1.0, 0.005, 0.0), ("tiered 0.35 min, 0.0035 + 0.0032 a share", 0.35, 0.0035, 0.0032)):
    print("where 0.57% comes from: original 56 bought, whole shares,", tag, "mean round trip %.3f%%" % st.mean(fee_pct(r["qty"] * r["entry"], r["entry"], mi, sh, ex) for r in done))
sent = {"2026-07-28T15:55 LABD": 17.0, "2026-08-14T14:05 TECL": 13.85, "2026-11-06T15:35 SPXU": 22.98}
print("V1 proposed sizes quoted by the AI itself against my own:", {k: (v, next(r["size1"] for r in base if r["key"] == k)) for k, v in sent.items()})
print("lowest entry price", min(r["entry"] for r in base), "USD, so no order here reaches 200 shares and the per-share fee never matters at the actual size:", max(r["pos"] / r["entry"] for r in v1))


# ---------- with the V1 stop (the published net has no stop)
def stopped(r, stop):
    lvl = r["entry"] * (1 - stop / 100)
    for b in r["path"]:
        if b[3] <= lvl:
            return (min(lvl, b[1]) / r["entry"] - 1) * 100
    return r["gross"]


for r in base:
    r["g_stop0"], r["g_stop1"] = stopped(r, r["stop0"]), stopped(r, max(r["stop0"], 1.15 * r["vol"]))
print("\nstop hits same day, 85: AI stop", sum(r["low"] <= r["entry"] * (1 - r["stop0"] / 100) for r in base), "V1 stop", sum(r["low"] <= r["entry"] * (1 - max(r["stop0"], 1.15 * r["vol"]) / 100) for r in base))
print("85 with stops: AI %+.3f V1 %+.3f diff t %+.2f" % (st.mean(r["g_stop0"] for r in base), st.mean(r["g_stop1"] for r in base), cl([(r["day"], r["g_stop1"] - r["g_stop0"]) for r in base])[1]))
print("V1 79 with the V1 stop: gross %+.4f, net of the actual-size fixed fee %+.4f t %+.2f" % (st.mean(r["g_stop1"] for r in v1), *cl([(r["day"], r["g_stop1"] - r["fee_real"]) for r in v1])[:2]))
late = [(r["day"], (lambda a, b: (b[-1][4] / a[1] - 1) * 100)(*same_day(r["sym"], r["t"], r["day"], 10)) - st.mean((lambda a, b: (b[-1][4] / a[1] - 1) * 100)(*same_day(q, r["t"], r["day"], 10)) for q in (LONG if r["side"] == "LONG" else SHORT) if q != r["sym"])) for r in v1]
print("V1 entered 5 minutes later: excess %+.3f t %+.2f" % cl(late)[:2])

# ---------- consistency
print("\nCONSISTENCY of the reviewer (original run against the same prompt asked again)")
for name, rows in (("recovered (85)", base), ("only readable replies", [r for r in base if r["ai"]["orig"]["strict"]]), ("without 2026-08-14", [r for r in base if r["day"] != "2026-08-14"])):
    c = collections.Counter((r["orig"] == "VETO", r["ai"]["orig"]["v"] == "VETO") for r in rows)
    n = len(rows)
    same = c[True, True] + c[False, False]
    a, b = (c[True, True] + c[True, False]) / n, (c[True, True] + c[False, True]) / n
    ch = a * b + (1 - a) * (1 - b)
    three = sum(r["orig"] == r["ai"]["orig"]["v"] for r in rows)
    print(name, "same", same, "of", n, f"= {same / n:.1%} | by chance {ch * n:.1f} | kappa {(same / n - ch) / (1 - ch):.2f} | table both ok {c[False, False]} ok->veto {c[False, True]} veto->ok {c[True, False]} both veto {c[True, True]} | all three answers equal {three}")
print("the unreadable reply:", [(r["key"], r["orig"], r["ai"]["orig"]["v"]) for r in base if not r["ai"]["orig"]["strict"]])
h = list(csv.DictReader((rep / "swing_step1_data/prompt_hashes.csv").open(encoding="utf-8")))
print("hash file columns", list(h[0]), "rows", len(h))
hc = next(k for k in h[0] if "sha" in k.lower() or "hash" in k.lower())
vk = next((k for k in h[0] if "ver" in k.lower()), None)
hs = {(x["proposal"], x[vk]): x[hc] for x in h}
okh = [r for r in base if r["system"] and hashlib.sha256((r["system"] + "\0" + r["user"]).encode()).hexdigest() == hs.get((r["key"], "orig"))]
print("prompt asked again has the same hash as the rebuilt original prompt:", len(okh), "of", len(base))

# ---------- checks asked for by the backtest check
print("\nCHECKS")
for lab, f in ((f"USD {ACCOUNT:.0f} each, fixed fee x2", lambda r: 2 * fee_pct(ACCOUNT, r["entry"])), ("actual size, fixed fee x2", lambda r: 2 * r["fee_real"])):
    costline(lab, v1, f)
bad, dup, few, ndays = 0, 0, collections.Counter(), 0
for (sym, w), by_day in bars.items():
    for day in {r["day"] for r in trades}:
        b = by_day.get(day)
        if b is None:
            continue
        ndays += 1
        dup += len(b) != len({x[0] for x in b})
        bad += sum(not (0 < x[3] <= min(x[1], x[4]) <= max(x[1], x[4]) <= x[2]) for x in b)
        few[78 - len(b)] += 1
print("bars of the 22 funds on the 20 trade days:", ndays, "fund-days | duplicates", dup, "| impossible bars", bad, "| fund-days by missing 5m bars:", dict(sorted(few.items())))

# ---------- against the published table
pub = {r["key"]: r for r in json.loads((rep / "swing_step1_data/step1.json").read_text(encoding="utf-8"))["rows"]}
gapmax = collections.defaultdict(float)
for r in trades:
    q = pub[r["key"]]
    for mine, theirs in (("entry", q["entry"]), ("gross", q["ret"]["same"]), ("excess", q["excess"]["same"]), ("vol", q["vol"]), ("stop0", q["stop"])):
        gapmax[mine] = max(gapmax[mine], abs(r[mine] - theirs))
    assert r["orig"] == q["verdict"]
print("\nlargest gap to the published per-trade table, 87 rows:", {k: float(f"{v:.2e}") for k, v in gapmax.items()}, "| same keys", set(pub) == {r["key"] for r in trades})
keep = ["key", "day", "sym", "side", "orig", "entry", "gross", "bench", "excess", "stop0", "stop1", "vol", "size0", "size1", "final_v1", "pos", "fee_real"]
with (out / "trades.csv").open("w", newline="", encoding="utf-8") as fh:
    w = csv.writer(fh)
    w.writerow([*keep, "ai_orig", "ai_v1", "ai_v2", "v1_readable", "net_v1_actual_size"])
    for r in base:
        w.writerow([r[k] if not isinstance(r[k], float) else round(r[k], 6) for k in keep] + [r["ai"][v]["v"] for v in ("orig", "v1", "v2")] + [r["ai"]["v1"]["strict"], round(r["gross"] - r["fee_real"], 6)])
(out / "summary.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
