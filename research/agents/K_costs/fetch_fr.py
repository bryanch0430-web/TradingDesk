# ruff: noqa: E501
"""Download SEC Section 31 fee-rate orders and FINRA/NASD TAF filings from the Federal Register public API, one at a time."""

import html
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

out = Path(sys.argv[1])
S31 = "02-10932 02-5324 03-5282 03-11091 04-4802 04-10399 05-4214 05-8916 06-4192 07-2194 E8-4335 E8-10068 E9-4738 E9-10401 2010-4530 2010-10491 2011-10964 2012-1522 2012-5453 2013-10194 2014-03575 2015-00858 2016-00406 2017-11555 2018-08339 2019-04800 2020-00423 2021-01341 2022-07881 2023-01578 2024-08512 2025-06214 2026-04233".split()
TAF = "02-29314 02-29316 03-16007 03-19660 04-1760 2011-1727 2011-10716 2011-33589 2012-2394 2012-11246 2012-15806 2020-23141 2024-27764 2026-19393".split()
UA = {"User-Agent": "python-urllib research reader"}
for k in S31 + TAF:
    p = out / f"{k}.txt"
    if p.exists() and p.stat().st_size > 1000:
        continue
    try:
        m = json.load(
            urllib.request.urlopen(
                urllib.request.Request(
                    f"https://www.federalregister.gov/api/v1/documents/{k}.json?fields[]=publication_date&fields[]=title&fields[]=raw_text_url&fields[]=html_url&fields[]=body_html_url",
                    headers=UA,
                ),
                timeout=30,
            )
        )
        t = None
        for u in (m.get("raw_text_url"), m.get("body_html_url")):
            if not u:
                continue
            t = (
                urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=30)
                .read()
                .decode("utf-8", "replace")
            )
            if len(t) > 2000:
                break
        t = html.unescape(re.sub(r"<[^>]+>", "", t))
        p.write_text(f"{m['publication_date']} | {m['title']} | {m['html_url']}\n{t}", encoding="utf-8")
        print(k, m["publication_date"], len(t))
    except Exception as e:
        print(k, "ERR", e)
    time.sleep(0.4)
