"""Confirm title, authors, date, DOI of abstract-only papers through OpenAlex (no personal data sent)."""
import json, sys, time, urllib.parse, urllib.request
Q = ["Post-Earnings Announcement Drift: Bounds on Profitability for the Marginal Investor",
 "Market Efficiency and the Post-Earnings Announcement Drift Chung Hrazdil",
 "Liquidity and the Post-Earnings-Announcement Drift", "Arbitrage Risk and Post-Earnings-Announcement Drift",
 "The Extreme Future Stock Returns Following I/B/E/S Earnings Surprises",
 "Comparing the Post-Earnings Announcement Drift for Surprises Calculated from Analyst and Time Series Forecasts",
 "The Characteristics that Provide Independent Information about Average U.S. Monthly Stock Returns",
 "Event Day 0? After-Hours Earnings Announcements", "Market Reaction Surrounding the Filing of Periodic SEC Reports",
 "Investor Inattention and Friday Earnings Announcements", "On the Reliability of I/B/E/S Earnings Announcement Dates and Forecasts",
 "Who Pays Attention to SEC Form 8-K?", "Market reaction to earnings news: A unified test of information risk and transaction costs",
 "Market (In)Attention and the Strategic Scheduling and Timing of Earnings Announcements", "Momentum and post-earnings-announcement drift anomalies: The role of liquidity risk"]
sys.stdout.reconfigure(encoding="utf-8")
for q in Q:
    u = "https://api.openalex.org/works?per-page=2&filter=title.search:" + urllib.parse.quote(q.replace(",", " ").replace(":", " ").replace("?", " ").replace("|", " "))
    try:
        for w in json.load(urllib.request.urlopen(u, timeout=30))["results"]:
            j = ((w.get("primary_location") or {}).get("source") or {}).get("display_name")
            print(w["title"], "|", ", ".join(a["author"]["display_name"] for a in w["authorships"]), "|", w["publication_date"], "|", j, "|", w["doi"])
    except Exception as e: print("ERR", q, e)
    print("-"); time.sleep(0.4)
