"""News pre-filter: stop spurious ETF mappings before they spawn LLM research runs.

Offline: no network; parsing and matching only.
"""

from __future__ import annotations

from event_desk import news, settings, taxonomy

NVDA_ALIASES = ["nvidia"]


def _fh(headline: str, summary: str = "", related: str = "") -> dict:
    return {
        "headline": headline,
        "summary": summary,
        "related": related,
        "url": f"https://x/{hash(headline)}",
        "source": "Yahoo",
        "datetime": 1765300000,
    }


def test_finnhub_query_ticker_not_injected_when_article_does_not_mention_it():
    rows = [_fh("Eli Lilly Is Near a Record High. Novo Nordisk Is Down 70%. Here's My Honest Take on Both")]
    [item] = news.parse_finnhub_news(rows, default_ticker="NVDA", aliases=NVDA_ALIASES)
    assert item["tickers"] == []
    assert item["query_ticker"] == "NVDA"


def test_finnhub_query_ticker_kept_when_company_name_or_symbol_is_mentioned():
    [by_name] = news.parse_finnhub_news([_fh("Nvidia earnings beat estimates on data-center demand")], default_ticker="NVDA", aliases=NVDA_ALIASES)
    [by_symbol] = news.parse_finnhub_news([_fh("Options traders pile into NVDA calls")], default_ticker="NVDA", aliases=NVDA_ALIASES)
    [in_summary] = news.parse_finnhub_news([_fh("Chip stocks rally", summary="Nvidia led gains")], default_ticker="NVDA", aliases=NVDA_ALIASES)
    assert by_name["tickers"] == ["NVDA"]
    assert by_symbol["tickers"] == ["NVDA"]
    assert in_summary["tickers"] == ["NVDA"]


def test_finnhub_related_equal_to_query_ticker_is_treated_as_query_default():
    # Finnhub company-news may echo the queried symbol in `related`; that is not evidence the article is about it.
    rows = [_fh("Eli Lilly Is Near a Record High. Novo Nordisk Is Down 70%.", related="NVDA")]
    [item] = news.parse_finnhub_news(rows, default_ticker="NVDA", aliases=NVDA_ALIASES)
    assert item["tickers"] == []
    [kept] = news.parse_finnhub_news([_fh("Nvidia unveils new GPU", related="NVDA")], default_ticker="NVDA", aliases=NVDA_ALIASES)
    assert kept["tickers"] == ["NVDA"]


def test_finnhub_explicit_related_field_is_still_trusted():
    [item] = news.parse_finnhub_news([_fh("Unrelated-looking title", related="NVDA,AMD")], default_ticker="NVDA", aliases=NVDA_ALIASES)
    assert item["tickers"] == ["NVDA", "AMD"]


def test_spurious_eli_lilly_item_no_longer_maps_to_semis():
    cfg = settings.load()
    [item] = news.parse_finnhub_news(
        [_fh("Eli Lilly Is Near a Record High. Novo Nordisk Is Down 70%. Here's My Honest Take on Both")],
        default_ticker="NVDA",
        aliases=(cfg["news"]["finnhub"].get("ticker_aliases") or {}).get("NVDA"),
    )
    mapped, _ = taxonomy.match_news(item, cfg)
    assert "SOXL" not in mapped and "SOXS" not in mapped


def test_wall_street_alone_does_not_map_to_financials():
    cfg = settings.load()
    item = {"title": "Broadcom set to report earnings as Wall Street grows more skeptical of AI buildout", "summary": "", "tickers": []}
    mapped, _ = taxonomy.match_news(item, cfg)
    assert "FAS" not in mapped and "FAZ" not in mapped
    bank = {"title": "Regional banks rally after FDIC update", "summary": "", "tickers": []}
    assert "FAS" in taxonomy.match_news(bank, cfg)[0]


def test_opinion_and_listicle_titles_are_noise_but_official_items_are_not():
    cfg = settings.load()
    for title in (
        "Eli Lilly Is Near a Record High. Here's My Honest Take on Both",
        "Prediction: This Chip Stock Will Double by 2028",
        "3 Stocks That Explain the AI Trade",
        "Cathie Wood Goes Bargain Hunting: 1 AI Stock She Just Bought",
    ):
        assert news.is_noise_news({"source": "finnhub:Yahoo", "title": title}, cfg)[0], title
    for item in (
        {"source": "fed_press", "title": "Federal Reserve issues FOMC statement"},
        {"source": "bls_news", "title": "Consumer Price Index - November 2026"},
        {"source": "cnbc_top", "title": "Nvidia earnings beat estimates on data-center demand"},
    ):
        assert not news.is_noise_news(item, cfg)[0], item
