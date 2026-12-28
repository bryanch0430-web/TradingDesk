# ruff: noqa: E501
"""Write SEC Section 31 and FINRA/NASD TAF rates by effective date, and the regulatory cost of selling USD 1,280.

Rates and dates are copied from Federal Register documents (document numbers in the last column); the texts were
downloaded with fetch_fr.py. date basis: CONFIRMED = the day is stated in a Federal Register text. LATEST = the order gives only
the rule "later of <date> or 30 days after the regular appropriation"; the day shown is the first document that calls the rate
current, so the true start is earlier. UNCONFIRMED = derived from a proposed schedule.
"""

import csv
import sys
from decimal import Decimal as D
from pathlib import Path

SEC31 = [  # effective, USD per million of sales, date basis, note, FR document
    ("2003-04-01", "46.80", "CONFIRMED", "", "03-5282"),
    ("2004-02-22", "39.00", "CONFIRMED", "stated in 04-4802", "03-11091"),
    ("2004-04-01", "23.40", "CONFIRMED", "", "04-4802"),
    (
        "2005-01-07",
        "32.90",
        "CONFIRMED",
        "appropriation 2004-12-08 plus 30 days, stated in 05-4214",
        "04-10399",
    ),
    ("2005-04-01", "41.80", "CONFIRMED", "highest rate of the 2005-2020 period", "05-4214"),
    (
        "2006-05-03",
        "30.70",
        "LATEST",
        "started between 2005-10-01 and 2006-05-03 (in force in 06-4192)",
        "05-8916",
    ),
    (
        "2007-05-07",
        "15.30",
        "LATEST",
        "started between 2006-10-01 and 2007-05-07 (in force in 07-2194)",
        "06-4192",
    ),
    (
        "2008-01-25",
        "11.00",
        "CONFIRMED",
        "appropriation 2007-12-26 plus 30 days, stated in E8-4335",
        "07-2194",
    ),
    (
        "2008-04-01",
        "5.60",
        "CONFIRMED",
        "still applied 2008-10-01 to 2009-03-31 (E9-4738); the ordered 9.30 for FY2009 was overtaken",
        "E8-4335",
    ),
    (
        "2009-05-06",
        "25.70",
        "LATEST",
        "started between 2009-04-01 and 2009-05-06 (in force in E9-10401)",
        "E9-4738",
    ),
    ("2010-01-15", "12.70", "CONFIRMED", "applied from 1/15/10, stated in 2010-4530", "E9-10401"),
    ("2010-04-01", "16.90", "CONFIRMED", "", "2010-4530"),
    (
        "2011-05-06",
        "19.20",
        "LATEST",
        "started between 2010-10-01 and 2011-05-06 (in force in 2011-10964). The ordered 15.10 for FY2012 never applied (2012-1522)",
        "2010-10491",
    ),
    ("2012-02-21", "18.00", "CONFIRMED", "", "2012-1522"),
    ("2012-04-01", "22.40", "CONFIRMED", "", "2012-5453"),
    ("2013-05-25", "17.40", "CONFIRMED", "", "2013-10194"),
    ("2014-03-18", "22.10", "CONFIRMED", "", "2014-03575"),
    ("2015-02-14", "18.40", "CONFIRMED", "", "2015-00858"),
    ("2016-02-16", "21.80", "CONFIRMED", "", "2016-00406"),
    ("2017-07-04", "23.10", "CONFIRMED", "", "2017-11555"),
    ("2018-05-22", "13.00", "CONFIRMED", "", "2018-08339"),
    ("2019-04-16", "20.70", "CONFIRMED", "", "2019-04800"),
    ("2020-02-18", "22.10", "CONFIRMED", "", "2020-00423"),
    ("2021-02-25", "5.10", "CONFIRMED", "", "2021-01341"),
    ("2022-05-14", "22.90", "CONFIRMED", "", "2022-07881"),
    ("2023-02-27", "8.00", "CONFIRMED", "", "2023-01578"),
    ("2024-05-22", "27.80", "CONFIRMED", "", "2024-08512"),
    ("2025-05-14", "0.00", "CONFIRMED", "", "2025-06214"),
    ("2026-04-04", "20.60", "CONFIRMED", "current", "2026-04233"),
]
TAF = [  # effective, USD per share sold, cap per trade, basis, note, FR document
    (
        "2003-08-04",
        "0.0001",
        "10.00",
        "LATEST",
        "date the approval was published; start day not seen",
        "03-19660",
    ),
    (
        "2004-12-01",
        "0.000075",
        "3.75",
        "UNCONFIRMED",
        "derived: approved 2004-10-01, proposed start on the first day of the month after 30 days",
        "04-1760; 2011-10716",
    ),
    ("2011-07-01", "0.000090", "4.50", "CONFIRMED", "", "2011-10716; 2011-33589"),
    ("2012-03-01", "0.000095", "4.75", "CONFIRMED", "", "2012-15806"),
    (
        "2012-07-01",
        "0.000119",
        "5.95",
        "CONFIRMED",
        "intended date stated in 2012-15806; rate still current in 2020-23141",
        "2012-15806",
    ),
    ("2022-01-01", "0.000130", "6.49", "CONFIRMED", "calendar-year schedule", "2020-23141"),
    ("2023-01-01", "0.000145", "7.27", "CONFIRMED", "", "2020-23141"),
    ("2024-01-01", "0.000166", "8.30", "CONFIRMED", "unchanged in 2025", "2020-23141; 2024-27764"),
    (
        "2026-01-01",
        "0.000195",
        "9.79",
        "CONFIRMED",
        "unchanged planned for 2027 and 2028",
        "2024-27764; 2026-19393",
    ),
    (
        "2026-10-01",
        "0",
        "0",
        "CONFIRMED",
        "fee holiday to 2026-12-31, footnote 3 of the IBKR HK stock page",
        "SR-FINRA-2026-021 (not opened, finra.org blocks scripts)",
    ),
    (
        "2027-01-01",
        "0.000195",
        "9.79",
        "CONFIRMED",
        "after the holiday; 2027 and 2028 listed as no change",
        "2026-19393",
    ),
]


def at(table, day):
    return [r for r in table if r[0] <= day][-1]


if __name__ == "__main__":
    out = Path(sys.argv[1])
    for name, tab, head in (
        ("sec31_rates.csv", SEC31, ["effective", "usd_per_million", "date_basis", "note", "fr_document"]),
        (
            "taf_rates.csv",
            TAF,
            ["effective", "usd_per_share", "cap_per_trade", "date_basis", "note", "source"],
        ),
    ):
        assert [r[0] for r in tab] == sorted(r[0] for r in tab)
        with open(out / name, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(head)
            w.writerows(tab)
    print(
        "| Mid-year | Sec. 31 per million | on 1,280 sale | TAF per share | TAF on 256 shares (price 5) | TAF on 25 shares (price 50) | total bps at 5 | total bps at 50 |"
    )
    print("|---:|" + "---:|" * 7)
    for y in range(2004, 2027):
        d = f"{y}-07-01"
        s, t = D(at(SEC31, d)[1]), D(at(TAF, d)[1])
        a, b5, b50 = s * 1280 / 10**6, t * 256, t * 25
        print(
            f"| {y} | {s} | {a:.4f} | {t} | {b5:.4f} | {b50:.4f} | {(a + b5) / 1280 * 10000:.2f} | {(a + b50) / 1250 * 10000:.2f} |"
        )
