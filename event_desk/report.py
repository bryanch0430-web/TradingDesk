"""Daily report as a self-contained HTML page plus a JSON copy. All external text is escaped."""

from __future__ import annotations

import html
import json

from event_desk import settings

CSS = """body{font:14px/1.5 system-ui,sans-serif;margin:24px;max-width:1100px;color:#1b1f24}
h1{font-size:20px}h2{font-size:16px;margin-top:28px;border-bottom:1px solid #d0d7de;padding-bottom:4px}
table{border-collapse:collapse;width:100%;margin:8px 0}th,td{border:1px solid #d0d7de;padding:4px 8px;text-align:left}
th{background:#f6f8fa}td.n{text-align:right;font-variant-numeric:tabular-nums}
.BULL{color:#116329}.BEAR{color:#a40e26}.NEUTRAL{color:#57606a}.note{color:#57606a;font-size:13px}
.box{border:1px solid #d0d7de;background:#fff8c5;padding:8px 12px;margin:8px 0}"""


def e(x) -> str:
    return html.escape("" if x is None else str(x))


def table(head: list[str], rows: list[list[str]], numeric: set[int] = frozenset()) -> str:
    th = "".join(f"<th>{e(h)}</th>" for h in head)
    body = "".join("<tr>" + "".join(f'<td class="n">{c}</td>' if i in numeric else f"<td>{c}</td>" for i, c in enumerate(r)) + "</tr>" for r in rows)
    return f"<table><tr>{th}</tr>{body}</table>"


def render(doc: dict) -> str:
    p = [f"<!doctype html><meta charset='utf-8'><title>desk {e(doc['as_of'])}</title><style>{CSS}</style>"]
    p.append(f"<h1>Leveraged-ETF desk: bars to {e(doc['as_of'])}</h1>")
    mode = doc.get("mode", "LOG_ONLY")
    p.append(
        f"<p class='note'>Generated {e(doc['generated_taipei'])} (Asia/Taipei). Execution: <b>{e(mode)}</b>"
        f"{' (' + e(doc.get('mode_note')) + ')' if doc.get('mode_note') else ''}. Orders, when sent, go only to the IBKR "
        "PAPER account (simulated). The agent section is model output; it is not advice.</p>"
    )
    h = doc["holdings"]
    src = h.get("source", "csv")
    label = {
        "ibkr_paper": f"IBKR paper account {h.get('account', '')}, read-only snapshot {h.get('taken_utc', '')} UTC",
        "csv": "data/desk/holdings.csv",
    }
    p.append(f"<h2>Holdings ({e(label.get(src, 'unavailable'))})</h2>")
    if h.get("note"):
        p.append(f"<div class='box'>{e(h['note'])}</div>")
    if h.get("account_values"):
        p.append(table(["Account value", "USD"], [[e(k), e(v)] for k, v in h["account_values"].items()], {1}))
    rows = [
        [
            e(r["symbol"]),
            e(r["quantity"]),
            e(r.get("avg_cost")),
            e(r.get("last")),
            e(r.get("value")),
            e(r.get("pnl")),
            e(r.get("pnl_pct")),
        ]
        for r in h["rows"]
    ]
    p.append(
        table(
            ["Symbol", "Quantity", "Avg cost", "Last close", "Value USD", "P&L USD", "P&L %"],
            rows,
            {1, 2, 3, 4, 5, 6},
        )
    )
    p.append(f"<p class='note'>Total of priced rows: USD {e(h['total_priced_value'])}. Unpriced: {e(', '.join(h['unpriced']) or 'none')}.</p>")
    if h.get("open_orders"):
        orows = [[e(o["symbol"]), e(o["action"]), e(o["quantity"]), e(o["type"]), e(o["status"]), e(o["order_ref"])] for o in h["open_orders"]]
        p.append("<h3>Open orders</h3>" + table(["Symbol", "Action", "Qty", "Type", "Status", "orderRef"], orows, {2}))

    p.append("<h2>Pattern alerts on the last bar</h2>")
    arows = []
    for s in doc["symbols"]:
        for a in s["alerts"]:
            arows.append(
                [
                    e(s["symbol"]),
                    e(s["theme"]),
                    f"<span class='{e(a['bias'])}'>{e(a['code'])}</span>",
                    e(a["bias"]),
                    e(a["detail"]),
                ]
            )
    p.append(table(["Symbol", "Theme", "Alert", "Bias (fund's own chart)", "Detail"], arows) if arows else "<p>No alerts.</p>")

    p.append("<h2>Universe snapshot</h2>")
    srows = []
    for s in doc["symbols"]:
        f = s["features"]
        srows.append(
            [
                e(s["symbol"]),
                e(f"{s['leverage']}x {s['side']}"),
                e(s["theme"]),
                e(s["asof"]),
                e(f["close"]),
                e(f["chg_1d_pct"]),
                e(f["chg_5d_pct"]),
                e(f["chg_20d_pct"]),
                e(f["rsi14"]),
                e(f["atr14_pct"]),
                e(f["vol_ratio20"]),
                e(f["trend"]),
                e(len(s["alerts"])),
            ]
        )
    p.append(
        table(
            [
                "Symbol",
                "Type",
                "Theme",
                "Bar",
                "Close",
                "1d %",
                "5d %",
                "20d %",
                "RSI14",
                "ATR %",
                "Vol x",
                "Trend",
                "Alerts",
            ],
            srows,
            {4, 5, 6, 7, 8, 9, 10, 12},
        )
    )
    if doc["data_issues"]:
        p.append("<h2>Data issues</h2><ul>" + "".join(f"<li>{e(x)}</li>" for x in doc["data_issues"]) + "</ul>")

    t = doc["trigger"]
    p.append("<h2>Trigger</h2>")
    p.append(f"<p>{'FIRED' if t['fire'] else 'not fired'}: {e('; '.join(t['reasons']) or 'no reason met')}.</p>")

    p.append("<h2>Agent decision</h2>")
    d = doc.get("decision")
    if d is None:
        p.append(f"<p>{e(doc.get('decision_note') or 'The model was not called.')}</p>")
    else:
        p.append(f"<p class='note'>id {e(d['decision_id'])}; model {e(', '.join(d.get('models') or []) or 'unknown')}; status {e(d['status'])}.</p>")
        if d.get("tool_calls"):
            p.append("<p class='note'>Tools the agent used, in order: " + e(" → ".join(t["tool"] for t in d["tool_calls"])) + "</p>")
        if d.get("market_view"):
            p.append(f"<p><b>Market view:</b> {e(d['market_view'])}</p>")
        if d.get("decisions"):
            drows = [
                [
                    e(x["symbol"]),
                    e(x["action"]),
                    e(x["size_pct"]),
                    e(x["holding_days"]),
                    e(x["stop_pct"]),
                    e(x["conviction"]),
                    e(", ".join(x["evidence"])),
                    e(x["rationale"]),
                ]
                for x in d["decisions"]
            ]
            p.append(
                table(
                    ["Symbol", "Action", "Size %", "Days", "Stop %", "Conviction", "Evidence", "Rationale"],
                    drows,
                    {2, 3, 4, 5},
                )
            )
        else:
            p.append(f"<p><b>No trade.</b> {e(d.get('no_trade_reason'))}</p>")
        if d.get("errors"):
            p.append("<p class='note'>Rejected or failed: " + e("; ".join(d["errors"])) + "</p>")

    o = doc.get("orders")
    if o is not None:
        p.append("<h2>Paper orders (IBKR paper account, market-on-open)</h2>")
        if o.get("results"):
            rrows = [
                [
                    e(r["symbol"]),
                    e(r["action"]),
                    e(r["quantity"]),
                    e(r.get("ref_price")),
                    e(r.get("notional")),
                    e(r["status"]),
                    e("; ".join(r.get("messages") or [])),
                ]
                for r in o["results"]
            ]
            p.append(table(["Symbol", "Action", "Qty", "Ref close", "Notional USD", "Status", "Broker messages"], rrows, {2, 3, 4}))
        if o.get("skipped"):
            p.append("<ul>" + "".join(f"<li>{e(x)}</li>" for x in o["skipped"]) + "</ul>")
        if o.get("error"):
            p.append(f"<p class='note'>No order sent: {e(o['error'])}</p>")

    p.append(f"<h2>News used ({len(doc['news'])} items, newest first)</h2>")
    nrows = []
    for n in doc["news"]:
        url = n.get("url") or ""
        title = f"<a href='{e(url)}'>{e(n['title'])}</a>" if url.startswith("https://") else e(n["title"])
        nrows.append([e(n["id"]), e((n.get("published_utc") or "")[:16]), e(n["source"]), title])
    p.append(table(["id", "Published (UTC)", "Source", "Headline"], nrows) if nrows else "<p>No recent news.</p>")
    p.append("<p class='note'>Sources: " + e("; ".join(f"{k}: {v}" for k, v in doc["news_sources"].items())) + "</p>")
    return "\n".join(p)


def write(doc: dict) -> tuple[str, str]:
    stem = settings.REPORTS / f"desk_{doc['as_of']}"
    hp, jp = stem.with_suffix(".html"), stem.with_suffix(".json")
    hp.write_text(render(doc), encoding="utf-8")
    jp.write_text(json.dumps(doc, ensure_ascii=False, indent=1), encoding="utf-8")
    return str(hp), str(jp)
