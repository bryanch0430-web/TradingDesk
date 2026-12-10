"""News collection: RSS feeds (conditional HTTP polling), Massive ticker-news, and push ingestion.

Every item is stored once in data/desk/news/news.jsonl and/or DeskStore (SQLite).
News text is untrusted third-party content: it is only ever passed to the model as quoted data,
never as instructions.
"""

from __future__ import annotations

import datetime as dt
import email.utils
import hashlib
import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from event_desk import release_guard, settings
from event_desk.data import DataError, Massive, RateLimited

STORE = settings.NEWS / "news.jsonl"
MAX_FEED_BYTES = 2_000_000
_TAG = re.compile(r"<[^>]+>")
_WS = re.compile(r"\s+")
UA = "desk-news-reader/0.2"
FINNHUB_BASE = "https://finnhub.io/api/v1"
OFFICIAL_GOV_SOURCES = frozenset({"fed_press", "bls_news", "sec_press", "fda_press", "eia_today"})
OFFICIAL_GOV_HOSTS = frozenset(
    {
        "www.federalreserve.gov",
        "federalreserve.gov",
        "www.bls.gov",
        "bls.gov",
        "www.sec.gov",
        "sec.gov",
        "www.fda.gov",
        "fda.gov",
        "www.eia.gov",
        "eia.gov",
    }
)
_GOV_BODY_CACHE: dict[str, str] = {}
_NOISE_BLOCK_RE = re.compile(r"<!--.*?-->|<(script|style|noscript|nav|header|footer)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_ARTICLE_CONTAINER_RE = re.compile(
    r"<article\b[^>]*>(.*?)</article>|<div\b[^>]*\bid=[\"']article[\"'][^>]*>(.*?)</div>|<main\b[^>]*>(.*?)</main>",
    re.IGNORECASE | re.DOTALL,
)
_PARA_RE = re.compile(r"<p\b[^>]*>(.*?)</p>", re.IGNORECASE | re.DOTALL)
SEC_EDGAR_8K_URL = (
    "https://www.sec.gov/cgi-bin/browse-edgar"
    "?action=getcurrent&type=8-K&company=&dateb=&owner=include&count={count}&output=atom"
)
SEC_ENTITY_TICKERS: dict[str, str] = {
    "nvidia": "NVDA",
    "advanced micro devices": "AMD",
    "broadcom": "AVGO",
    "intel corp": "INTC",
    "qualcomm": "QCOM",
    "micron technology": "MU",
    "applied materials": "AMAT",
    "lam research": "LRCX",
    "kla corp": "KLAC",
    "texas instruments": "TXN",
    "marvell technology": "MRVL",
    "apple inc": "AAPL",
    "microsoft": "MSFT",
    "amazon.com": "AMZN",
    "meta platforms": "META",
    "alphabet inc": "GOOGL",
    "tesla, inc": "TSLA",
    "tesla inc": "TSLA",
    "netflix": "NFLX",
    "salesforce": "CRM",
    "oracle corp": "ORCL",
    "adobe inc": "ADBE",
    "palantir": "PLTR",
    "jpmorgan": "JPM",
    "bank of america": "BAC",
    "wells fargo": "WFC",
    "goldman sachs": "GS",
    "morgan stanley": "MS",
    "blackrock": "BLK",
    "charles schwab": "SCHW",
    "amgen": "AMGN",
    "gilead": "GILD",
    "vertex pharmaceuticals": "VRTX",
    "regeneron": "REGN",
    "moderna": "MRNA",
    "biogen": "BIIB",
    "exxon mobil": "XOM",
    "chevron": "CVX",
    "schlumberger": "SLB",
    "conocophillips": "COP",
    "occidental petroleum": "OXY",
    "newmont": "NEM",
    "agnico eagle": "AEM",
    "wheaton precious": "WPM",
    "barrick": "GOLD",
    "pan american silver": "PAAS",
    "hecla mining": "HL",
    "coeur mining": "CDE",
    "coinbase global": "COIN",
    "microstrategy": "MSTR",
}


def clean(text: str | None, limit: int) -> str:
    t = _WS.sub(" ", html.unescape(_TAG.sub(" ", text or ""))).strip()
    return t[:limit]


def clear_gov_body_cache() -> None:
    _GOV_BODY_CACHE.clear()


def extract_official_press_body(html_text: str, limit: int = 900) -> str:
    stripped = _NOISE_BLOCK_RE.sub(" ", html_text or "")
    m = _ARTICLE_CONTAINER_RE.search(stripped)
    region = next((g for g in m.groups() if g), stripped) if m else stripped
    paras = [p for p in _PARA_RE.findall(region) if clean(p, 200)]
    if paras:
        body = clean(" ".join(paras), limit)
        if body:
            return body
    return clean(region, limit)


def enrich_official_item_summary(
    item: dict,
    *,
    now_utc: dt.datetime,
    max_age_hours: float = 6.0,
    opener=urllib.request.urlopen,
) -> bool:
    if str(item.get("source") or "") not in OFFICIAL_GOV_SOURCES:
        return False
    title = str(item.get("title") or "").strip()
    summary = str(item.get("summary") or "").strip()
    is_title_only = len(summary) < 40 or summary.lower().strip(". ") == title.lower().strip(". ")
    if not is_title_only:
        return False
    url = str(item.get("url") or "").strip()
    if not url:
        return False
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or host not in OFFICIAL_GOV_HOSTS:
        return False
    pub_raw = item.get("published_utc")
    if pub_raw:
        try:
            pub_dt = settings.parse_utc(str(pub_raw))
            age_h = (now_utc - pub_dt).total_seconds() / 3600.0
            if age_h > max_age_hours or age_h < -1.0:
                return False
        except Exception:
            return False

    body = _GOV_BODY_CACHE.get(url)
    if body is None:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with opener(req, timeout=8) as r:
                raw_bytes = r.read(400_000)
            body = extract_official_press_body(raw_bytes.decode("utf-8", errors="replace"), limit=900)
        except Exception:
            return False
        if not body:
            return False
        _GOV_BODY_CACHE[url] = body
        while len(_GOV_BODY_CACHE) > 256:
            _GOV_BODY_CACHE.pop(next(iter(_GOV_BODY_CACHE)), None)

    if len(body) > len(summary):
        item["summary"] = body
        return True
    return False


def item_id(url: str, title: str) -> str:
    return hashlib.sha1((url or title).encode("utf-8")).hexdigest()[:12]


def _when(text: str | None) -> str | None:
    if not text:
        return None
    try:
        d = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError):
        try:
            d = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(dt.timezone.utc).isoformat(timespec="seconds")


def parse_rss(xml_bytes: bytes, source: str) -> list[dict]:
    """RSS 2.0 or Atom. Returns items without fetched_utc."""
    root = ET.fromstring(xml_bytes)
    out = []
    for el in root.iter():
        tag = el.tag.rsplit("}", 1)[-1]
        if tag not in ("item", "entry"):
            continue
        f: dict[str, str] = {}
        for ch in el:
            k = ch.tag.rsplit("}", 1)[-1]
            if k == "link" and not (ch.text or "").strip():
                f.setdefault("link", ch.attrib.get("href", ""))
            elif k not in f:
                f[k] = ch.text or ""
        title = clean(f.get("title"), 300)
        if not title:
            continue
        url = (f.get("link") or "").strip()
        out.append(
            {
                "id": item_id(url, title),
                "source": source,
                "published_utc": _when(f.get("pubDate") or f.get("published") or f.get("updated")),
                "title": title,
                "summary": clean(f.get("description") or f.get("summary"), 300),
                "url": url,
                "tickers": [],
            }
        )
    return out


def fetch_rss(name: str, url: str, opener=urllib.request.urlopen) -> list[dict]:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with opener(req, timeout=30) as r:
        return parse_rss(r.read(MAX_FEED_BYTES), name)


def fetch_rss_conditional(
    name: str,
    url: str,
    http_state: dict[str, dict[str, str]],
    opener=urllib.request.urlopen,
) -> tuple[list[dict], bool]:
    """Fetch RSS with ETag / If-Modified-Since caching. Returns (items, not_modified)."""
    headers = {"User-Agent": UA}
    prev = http_state.get(name) or {}
    if prev.get("etag"):
        headers["If-None-Match"] = prev["etag"]
    if prev.get("last_modified"):
        headers["If-Modified-Since"] = prev["last_modified"]
    req = urllib.request.Request(url, headers=headers)
    try:
        with opener(req, timeout=20) as r:
            raw = r.read(MAX_FEED_BYTES)
            resp_headers = getattr(r, "headers", None)
            if resp_headers is not None:
                etag = resp_headers.get("ETag")
                lm = resp_headers.get("Last-Modified")
                if etag or lm:
                    http_state[name] = {
                        k: v for k, v in {"etag": etag or "", "last_modified": lm or ""}.items() if v
                    }
            return parse_rss(raw, name), False
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return [], True
        raise


def parse_massive(body: dict) -> list[dict]:
    out = []
    for r in body.get("results") or []:
        title = clean(r.get("title"), 300)
        if not title:
            continue
        url = str(r.get("article_url") or "")
        pub = r.get("publisher") or {}
        out.append(
            {
                "id": item_id(url, title),
                "source": "massive:" + clean(str(pub.get("name") or ""), 40),
                "published_utc": _when(str(r.get("published_utc") or "")),
                "title": title,
                "summary": clean(r.get("description"), 300),
                "url": url,
                "tickers": release_guard.filter_allowed(str(t) for t in (r.get("tickers") or []))[:12],
            }
        )
    return out


def normalize_push_news(payload: dict, now_utc: dt.datetime) -> dict:
    """Normalize an inbound push/webhook news item."""
    title = clean(str(payload.get("title") or ""), 300)
    if not title:
        raise ValueError("news title is required")
    url = str(payload.get("url") or "").strip()
    source = clean(str(payload.get("source") or "push"), 60) or "push"
    pub = _when(payload.get("published_utc"))
    recv = _when(payload.get("received_utc")) or now_utc.astimezone(dt.timezone.utc).isoformat(timespec="seconds")
    raw_tickers = release_guard.filter_allowed(
        str(t).strip().upper() for t in (payload.get("tickers") or []) if str(t).strip()
    )[:12]
    nid = str(payload.get("id") or "").strip() or item_id(url, title)
    return {
        "id": nid,
        "source": source,
        "transport": "push",
        "published_utc": pub,
        "received_utc": recv,
        "fetched_utc": recv,
        "title": title,
        "summary": clean(str(payload.get("summary") or ""), 300),
        "url": url,
        "tickers": raw_tickers,
    }


def poll_rss(
    cfg: dict,
    now_utc: dt.datetime,
    http_state: dict[str, dict[str, str]] | None = None,
    opener=urllib.request.urlopen,
) -> tuple[list[dict], dict[str, str]]:
    """Poll all configured RSS feeds and attach received_utc."""
    state = http_state if http_state is not None else {}
    recv_s = now_utc.astimezone(dt.timezone.utc).isoformat(timespec="seconds")
    max_age_h = float(cfg.get("news", {}).get("max_trigger_news_age_hours", 6))
    items: list[dict] = []
    status: dict[str, str] = {}
    for feed in cfg.get("news", {}).get("rss", []):
        name, url = feed["name"], feed["url"]
        try:
            batch, not_mod = fetch_rss_conditional(name, url, state, opener=opener)
            if not_mod:
                status[name] = "304 not modified"
                continue
            for it in batch:
                it["transport"] = "poll"
                it["received_utc"] = recv_s
                it["fetched_utc"] = recv_s
                enrich_official_item_summary(it, now_utc=now_utc, max_age_hours=max_age_h, opener=opener)
            items.extend(batch)
            status[name] = f"ok: {len(batch)} items"
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, ET.ParseError, ValueError) as exc:
            status[name] = f"failed: {type(exc).__name__}"
    return items, status


def poll_massive(
    cfg: dict,
    client: Massive | None,
    now_utc: dt.datetime,
    cursor: int = 0,
    batch_size: int | None = None,
) -> tuple[list[dict], dict[str, str]]:
    """Poll Massive reference news within rate limits (supports round-robin batching)."""
    tickers = [
        release_guard.assert_allowed(t, context="news.poll_massive")
        for t in (cfg.get("news", {}).get("massive_tickers", []))
    ]
    if client is None:
        return [], {"massive": "disabled (no API key)"}
    if not tickers:
        return [], {}
    if batch_size and 0 < batch_size < len(tickers):
        selected = [tickers[(cursor + i) % len(tickers)] for i in range(batch_size)]
    else:
        selected = tickers
    recv_s = now_utc.astimezone(dt.timezone.utc).isoformat(timespec="seconds")
    items: list[dict] = []
    status: dict[str, str] = {}
    for t in selected:
        label = f"massive_news_{t}"
        try:
            body = client.get(
                label,
                "/v2/reference/news",
                {"ticker": t, "limit": str(cfg.get("news", {}).get("massive_limit", 15)), "order": "desc"},
            )
            batch = parse_massive(body)
            for it in batch:
                it["transport"] = "poll"
                it["received_utc"] = recv_s
                it["fetched_utc"] = recv_s
            items.extend(batch)
            status[label] = f"ok: {len(batch)} items"
        except RateLimited:
            status[label] = "rate limited; stopped"
            break
        except DataError as exc:
            status[label] = f"failed: {exc}"
    return items, status


def _match_sec_entities(text: str) -> list[str]:
    low = text.lower()
    found: list[str] = []
    for kw, sym in SEC_ENTITY_TICKERS.items():
        if kw in low and sym not in found:
            found.append(sym)
    return found


def parse_sec_edgar_atom(xml_bytes: bytes) -> list[dict]:
    """Parse SEC EDGAR current 8-K Atom feed, keeping filings matching universe constituents."""
    items = parse_rss(xml_bytes, "sec_edgar_8k")
    matched: list[dict] = []
    for it in items:
        tickers = _match_sec_entities(f"{it['title']} {it.get('summary', '')}")
        if not tickers:
            continue
        matched.append({**it, "tickers": tickers})
    return matched


def poll_sec_edgar_8k(
    cfg: dict,
    now_utc: dt.datetime,
    http_state: dict[str, dict[str, str]] | None = None,
    opener=urllib.request.urlopen,
) -> tuple[list[dict], dict[str, str]]:
    """Poll official SEC EDGAR 8-K live Atom feed (conditional HTTP, zero API key)."""
    scfg = cfg.get("news", {}).get("sec_edgar", {})
    if not scfg.get("enabled", True):
        return [], {"sec_edgar_8k": "disabled"}
    count = max(10, min(100, int(scfg.get("count", 40))))
    ua = str(scfg.get("user_agent") or "DeskEventResearch research@desk-etf-app.org")
    url = SEC_EDGAR_8K_URL.format(count=count)
    state = http_state if http_state is not None else {}
    prev = state.get("sec_edgar_8k") or {}
    headers = {"User-Agent": ua, "Accept": "application/atom+xml,application/xml,*/*"}
    if prev.get("etag"):
        headers["If-None-Match"] = prev["etag"]
    if prev.get("last_modified"):
        headers["If-Modified-Since"] = prev["last_modified"]
    recv_s = now_utc.astimezone(dt.timezone.utc).isoformat(timespec="seconds")
    req = urllib.request.Request(url, headers=headers)
    try:
        with opener(req, timeout=20) as r:
            raw = r.read(MAX_FEED_BYTES)
            rh = getattr(r, "headers", None)
            if rh is not None:
                etag = rh.get("ETag")
                lm = rh.get("Last-Modified")
                if etag or lm:
                    state["sec_edgar_8k"] = {
                        k: v for k, v in {"etag": etag or "", "last_modified": lm or ""}.items() if v
                    }
            batch = parse_sec_edgar_atom(raw)
            for it in batch:
                it["transport"] = "poll"
                it["received_utc"] = recv_s
                it["fetched_utc"] = recv_s
            return batch, {"sec_edgar_8k": f"ok: {len(batch)} matched 8-K"}
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return [], {"sec_edgar_8k": "304 not modified"}
        return [], {"sec_edgar_8k": f"failed: HTTP {exc.code}"}
    except (urllib.error.URLError, TimeoutError, OSError, ET.ParseError, ValueError) as exc:
        return [], {"sec_edgar_8k": f"failed: {type(exc).__name__}"}


def _finnhub_epoch_iso(ts) -> str | None:
    try:
        val = int(float(ts))
        if val <= 0:
            return None
        return dt.datetime.fromtimestamp(val, tz=dt.timezone.utc).isoformat(timespec="seconds")
    except (TypeError, ValueError, OverflowError):
        return None


def _mentions_any(text: str, names) -> bool:
    for n in names or []:
        n = str(n).strip()
        if n and re.search(rf"(?<![A-Za-z0-9]){re.escape(n)}(?![A-Za-z0-9])", text, flags=re.IGNORECASE):
            return True
    return False


def parse_finnhub_news(rows: list[dict], default_ticker: str = "", aliases: list[str] | None = None) -> list[dict]:
    """Finnhub company-news rows -> news items.

    A row whose `related` is empty or only echoes the queried ticker keeps that ticker only if its title/summary
    mentions it (symbol or an alias). `related` naming other tickers is trusted as is.
    Finnhub also returns loosely related articles for a company query; injecting the query ticker into those
    mapped them to ETF themes they have nothing to do with (e.g. an Eli Lilly piece -> NVDA -> SOXL/SOXS).
    """
    out: list[dict] = []
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        title = clean(str(r.get("headline") or r.get("title") or ""), 300)
        if not title:
            continue
        url = str(r.get("url") or "").strip()
        src_name = clean(str(r.get("source") or "finnhub"), 40) or "finnhub"
        summary = clean(str(r.get("summary") or ""), 300)
        rel_raw = str(r.get("related") or "").strip()
        rel_set = {t.strip().upper() for t in re.split(r"[,;\s]+", rel_raw) if t.strip()}
        query_only = bool(default_ticker) and (not rel_set or rel_set == {str(default_ticker).upper()})
        if query_only and not _mentions_any(f"{title} {summary}", [default_ticker, *(aliases or [])]):
            raw_rel = ""
        else:
            raw_rel = rel_raw or str(default_ticker or "")
        tickers = release_guard.filter_allowed(t.strip().upper() for t in re.split(r"[,;\s]+", raw_rel) if t.strip())[:12]
        item = {
            "id": item_id(url, title),
            "source": f"finnhub:{src_name}",
            "published_utc": _finnhub_epoch_iso(r.get("datetime")),
            "title": title,
            "summary": summary,
            "url": url,
            "tickers": tickers,
        }
        if query_only and not raw_rel:
            item["query_ticker"] = str(default_ticker).upper()
        out.append(item)
    return out


def poll_finnhub(
    cfg: dict,
    now_utc: dt.datetime,
    *,
    api_key: str | None = None,
    cursor: int = 0,
    opener=urllib.request.urlopen,
) -> tuple[list[dict], dict[str, str]]:
    """Poll Finnhub general + rotating company news using X-Finnhub-Token header (key never in URL)."""
    fcfg = cfg.get("news", {}).get("finnhub", {})
    tickers = [
        release_guard.assert_allowed(t, context="news.poll_finnhub")
        for t in (fcfg.get("company_tickers", []))
    ]
    if not fcfg.get("enabled", True):
        return [], {"finnhub": "disabled"}
    key = (api_key if api_key is not None else settings.finnhub_key()).strip()
    if not key:
        return [], {"finnhub": "disabled (no API key)"}

    def _scrub(txt: str) -> str:
        return txt.replace(key, "<redacted>")

    def _get(url: str) -> list[dict]:
        req = urllib.request.Request(url, headers={"X-Finnhub-Token": key, "User-Agent": UA})
        with opener(req, timeout=15) as r:
            body = json.loads(r.read(MAX_FEED_BYTES).decode("utf-8"))
        return body if isinstance(body, list) else []

    recv_s = now_utc.astimezone(dt.timezone.utc).isoformat(timespec="seconds")
    items: list[dict] = []
    status: dict[str, str] = {}

    try:
        gen_rows = _get(f"{FINNHUB_BASE}/news?category=general")
        gen_items = parse_finnhub_news(gen_rows[:20])
        for it in gen_items:
            it["transport"] = "poll"
            it["received_utc"] = recv_s
            it["fetched_utc"] = recv_s
        items.extend(gen_items)
        status["finnhub_general"] = f"ok: {len(gen_items)} items"
    except Exception as exc:
        status["finnhub_general"] = _scrub(f"failed: {type(exc).__name__}: {exc}")[:120]

    batch_sz = max(1, int(fcfg.get("tickers_per_poll", 2)))
    if tickers:
        selected = [tickers[(cursor + i) % len(tickers)] for i in range(min(batch_sz, len(tickers)))]
        ny_to = now_utc.astimezone(settings.NY).date()
        ny_from = ny_to - dt.timedelta(days=2)
        for t in selected:
            lbl = f"finnhub_{t}"
            url = f"{FINNHUB_BASE}/company-news?symbol={t}&from={ny_from.isoformat()}&to={ny_to.isoformat()}"
            try:
                rows = _get(url)
                batch = parse_finnhub_news(rows[:15], default_ticker=t, aliases=(fcfg.get("ticker_aliases") or {}).get(t))
                for it in batch:
                    it["transport"] = "poll"
                    it["received_utc"] = recv_s
                    it["fetched_utc"] = recv_s
                items.extend(batch)
                status[lbl] = f"ok: {len(batch)} items"
            except Exception as exc:
                status[lbl] = _scrub(f"failed: {type(exc).__name__}: {exc}")[:120]
    return items, status


def load_store() -> list[dict]:
    if not STORE.exists():
        return []
    return [json.loads(x) for x in STORE.read_text(encoding="utf-8").splitlines() if x.strip()]


def collect(cfg: dict, client: Massive | None, now: dt.datetime, out=print) -> dict:
    """Fetch every source, append unseen items to news.jsonl. A failing source is reported and skipped."""
    known = {x["id"] for x in load_store()}
    fresh: list[dict] = []
    status: dict[str, str] = {}

    def take(items: list[dict], label: str) -> None:
        n = 0
        for it in items:
            if it["id"] in known:
                continue
            known.add(it["id"])
            it["fetched_utc"] = now.isoformat(timespec="seconds")
            fresh.append(it)
            n += 1
        status[label] = f"ok: {len(items)} items, {n} new"

    for feed in cfg["news"].get("rss", []):
        try:
            take(fetch_rss(feed["name"], feed["url"]), feed["name"])
        except (urllib.error.URLError, TimeoutError, OSError, ET.ParseError, ValueError) as exc:
            status[feed["name"]] = f"failed: {type(exc).__name__}"
    for t in cfg["news"].get("massive_tickers", []):
        release_guard.assert_allowed(t, context="news.collect")
    if client is not None:
        for t in cfg["news"].get("massive_tickers", []):
            label = f"massive_news_{t}"
            try:
                body = client.get(
                    label,
                    "/v2/reference/news",
                    {"ticker": t, "limit": str(cfg["news"].get("massive_limit", 15)), "order": "desc"},
                )
                take(parse_massive(body), label)
            except RateLimited:
                status[label] = "rate limited; stopped"
                break
            except DataError as exc:
                status[label] = f"failed: {exc}"
    if fresh:
        STORE.parent.mkdir(parents=True, exist_ok=True)
        with open(STORE, "a", encoding="utf-8", newline="\n") as f:
            for it in fresh:
                f.write(json.dumps(it, ensure_ascii=False) + "\n")
    for k, v in status.items():
        out(f"  {k}: {v}")
    return {"new": len(fresh), "sources": status}


def recent(now: dt.datetime, hours: int, limit: int) -> list[dict]:
    """Newest first, published (or, if unknown, fetched) within the lookback."""
    cut = (now - dt.timedelta(hours=hours)).isoformat(timespec="seconds")
    items = [x for x in load_store() if (x.get("published_utc") or x["fetched_utc"]) >= cut]
    items.sort(key=lambda x: x.get("published_utc") or x["fetched_utc"], reverse=True)
    return items[:limit]


def query_news_pit(
    store,
    as_of_utc: dt.datetime,
    query: str = "",
    symbol: str = "",
    hours: int = 48,
    limit: int = 25,
) -> list[dict]:
    """Point-in-time news query backed by DeskStore (never leaks news received/published after as_of_utc)."""
    return store.query_news_pit(as_of_utc=as_of_utc, query=query, symbol=symbol, hours=hours, limit=limit)


def is_noise_news(item: dict, cfg: dict | None = None) -> tuple[bool, str]:
    """Identify low-value press-release/promo/commentary articles that should be stored but not trigger AI."""
    ncfg = (cfg or {}).get("news", {})
    src = str(item.get("source") or "").lower()
    title = str(item.get("title") or "").lower()
    for pat in ncfg.get("noise_sources") or []:
        p = str(pat).strip().lower()
        if p and p in src:
            return True, f"noise_source:{p}"
    for pat in ncfg.get("noise_title_patterns") or []:
        p = str(pat).strip().lower()
        if p and p in title:
            return True, f"noise_title:{p}"
    return False, ""
