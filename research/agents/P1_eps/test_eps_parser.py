"""Tests of eps_parser on synthetic filings; no real company, no real number."""

import gzip

import pytest
from eps_parser import change_sign, duration, narrative, number, parse, period

HEAD = "<SEC-DOCUMENT>x.txt : {d}\n<ACCEPTANCE-DATETIME>{d}\nFILED AS OF DATE: {d}\n"


def filing(tmp_path, body: str, filed: str = "20080501", exhibit: str = "EX-99.1") -> str:
    text = HEAD.format(d=filed) + "<DOCUMENT>\n<TYPE>8-K\n<TEXT>\n<html><p>Item 2.02</p></html>\n</TEXT>\n"
    text += f"</DOCUMENT>\n<DOCUMENT>\n<TYPE>{exhibit}\n<TEXT>\n{body}\n</TEXT>\n</DOCUMENT>\n"
    p = tmp_path / "0000000000-08-000001.gz"
    p.write_bytes(gzip.compress(text.encode()))
    return str(p)


def html(rows: list[list], above: str = "") -> str:
    out = []
    for r in rows:
        cells = "".join(
            f'<td colspan="{c[1]}">{c[0]}</td>' if isinstance(c, tuple) else f"<td>{c}</td>" for c in r
        )
        out.append(f"<tr>{cells}</tr>")
    return f"<html><body><p>{above}</p><table>{''.join(out)}</table></body></html>"


def read(tmp_path, body: str, **k) -> tuple:
    r = parse(filing(tmp_path, body, **k))
    return r["eps"], r["eps_year_ago"], r["method"]


Q_9M = [
    ["", ("Three Months Ended September 30,", 2), ("Nine Months Ended September 30,", 2)],
    ["", "2008", "2007", "2008", "2007"],
    ["Revenues", "1,000", "900", "3,000", "2,700"],
]


def test_quarter_beside_nine_months(tmp_path):
    rows = [
        *Q_9M,
        ["Net income", "$ 100", "$ 80", "$ 310", "$ 290"],
        ["Basic earnings per share", "$ 0.51", "$ 0.41", "$ 1.56", "$ 1.46"],
        ["Diluted earnings per share", "$ 0.50", "$ 0.40", "$ 1.55", "$ 1.45"],
    ]
    r = parse(filing(tmp_path, html(rows), filed="20081101"))
    assert (r["eps"], r["eps_year_ago"], r["method"]) == (0.50, 0.40, "table:diluted")
    assert (r["net_income"], r["net_income_year_ago"], r["period_end"]) == (100, 80, "2008-09-30")
    assert r["confidence"] >= 0.9 and change_sign(r) == 1


def test_nine_months_printed_first(tmp_path):
    rows = [
        ["", ("Nine Months Ended September 30,", 2), ("Three Months Ended September 30,", 2)],
        ["", "2008", "2007", "2008", "2007"],
        ["Net income", "310", "290", "100", "120"],
        ["Diluted earnings per share", "1.55", "1.45", "0.50", "0.60"],
    ]
    assert read(tmp_path, html(rows), filed="20081101") == (0.50, 0.60, "table:diluted")


def test_split_cells_brackets_and_headings(tmp_path):
    """Dollar sign, digits and closing bracket in three cells; basic and diluted are only section headings."""
    rows = [
        ["", ("Three Months Ended March 31,", 7)],
        ["", ("2008", 3), "", ("2007", 3)],
        ["Net loss", "$", "(120", ")", "", "$", "(80", ")"],
        ["Basic loss per share:"],
        ["Net loss", "$", "(0.13", ")", "", "$", "(0.09", ")"],
        ["Diluted loss per share:"],
        ["Net loss", "$", "(0.12", ")", "", "$", "(0.08", ")"],
    ]
    assert read(tmp_path, html(rows)) == (-0.12, -0.08, "table:diluted")


def test_year_ago_first_and_prior_quarter_between(tmp_path):
    rows = [
        ["", ("Three Months Ended", 3)],
        ["", "March 31, 2007", "December 31, 2007", "March 31, 2008"],
        ["Net income", "50", "70", "60"],
        ["Diluted earnings per share", "0.25", "0.35", "0.30"],
    ]
    assert read(tmp_path, html(rows)) == (0.30, 0.25, "table:diluted")


def test_prior_quarter_only_is_not_a_comparison(tmp_path):
    rows = [
        ["", ("Three Months Ended", 2)],
        ["", "March 31, 2008", "December 31, 2007"],
        ["Net income", "60", "70"],
        ["Diluted earnings per share", "0.30", "0.35"],
    ]
    assert read(tmp_path, html(rows)) == (None, None, None)


def test_five_quarters(tmp_path):
    rows = [
        ["", ("Quarter Ended", 5)],
        ["", "Mar 31, 2007", "Jun 30, 2007", "Sep 30, 2007", "Dec 31, 2007", "Mar 31, 2008"],
        ["Net income", "50", "55", "65", "70", "60"],
        ["Diluted earnings per share", "0.25", "0.28", "0.32", "0.35", "0.30"],
    ]
    assert read(tmp_path, html(rows)) == (0.30, 0.25, "table:diluted")


@pytest.mark.parametrize("weeks", ["Twelve", "Thirteen", "Fourteen", "13", "14"])
def test_fiscal_quarters_in_weeks(tmp_path, weeks):
    rows = [
        ["", (f"{weeks} Weeks Ended", 2), ("Fifty-Two Weeks Ended", 2)],
        ["", "Feb. 2, 2008", "Feb. 3, 2007", "Feb. 2, 2008", "Feb. 3, 2007"],
        ["Net income", "60", "70", "200", "190"],
        ["Diluted earnings per share", "0.30", "0.35", "1.00", "0.95"],
    ]
    assert read(tmp_path, html(rows), filed="20080310") == (0.30, 0.35, "table:diluted")


def test_annual_table_alone_gives_nothing(tmp_path):
    rows = [
        ["", ("Year Ended December 31,", 2)],
        ["", "2007", "2006"],
        ["Net income", "200", "190"],
        ["Diluted earnings per share", "1.00", "0.95"],
    ]
    assert read(tmp_path, html(rows), filed="20080210") == (None, None, None)


def test_total_beats_continuing(tmp_path):
    rows = [
        ["", ("Three Months Ended March 31,", 2)],
        ["", "2008", "2007"],
        ["Net income", "20", "70"],
        ["Diluted earnings per share:"],
        ["Income from continuing operations", "0.40", "0.35"],
        ["Loss from discontinued operations", "(0.30)", "-"],
        ["Net income", "0.10", "0.35"],
    ]
    assert read(tmp_path, html(rows)) == (0.10, 0.35, "table:diluted")
    assert read(tmp_path, html(rows[:-1])) == (0.10, 0.35, "table:diluted:sum")
    rows[-1][0] = "Diluted EPS including discontinued operations"
    assert read(tmp_path, html(rows)) == (0.10, 0.35, "table:diluted")


def test_adjusted_and_other_per_share_rows_are_ignored(tmp_path):
    rows = [
        ["", ("Three Months Ended March 31,", 2)],
        ["", "2008", "2007"],
        ["Net income", "20", "30"],
        ["Diluted earnings per share", "0.10", "0.15"],
        ["Adjusted diluted earnings per share", "0.25", "0.20"],
        ["Non-GAAP earnings per share", "0.26", "0.21"],
        ["Pro forma net income per share", "0.27", "0.22"],
        ["Dividends declared per share", "0.05", "0.04"],
        ["Book value per share", "9.10", "8.90"],
        ["EPS effect of special items", "0.02", "0.01"],
    ]
    assert read(tmp_path, html(rows)) == (0.10, 0.15, "table:diluted")
    assert read(tmp_path, html(rows[:3] + rows[4:]))[2] == "net_income:table"


def test_diluted_dash_takes_the_basic_loss(tmp_path):
    rows = [
        ["", ("Three Months Ended March 31,", 2)],
        ["", "2008", "2007"],
        ["Net income (loss)", "30", "(60)"],
        ["Basic net income (loss) per share", "0.03", "(0.06)"],
        ["Diluted net income (loss) per share", "0.03", "-"],
    ]
    assert read(tmp_path, html(rows)) == (0.03, -0.06, "table:diluted")


def test_net_income_when_no_per_share_row(tmp_path):
    rows = [
        ["", ("Three Months Ended March 31,", 2)],
        ["", "2008", "2007"],
        ["Revenues", "900", "800"],
        ["Net loss on sale of assets", "(5)", "(1)"],
        ["Net income", "30", "60"],
    ]
    r = parse(filing(tmp_path, html(rows)))
    assert r["eps"] is None and r["method"] == "net_income:table"
    assert (r["net_income"], r["net_income_year_ago"], change_sign(r)) == (30, 60, -1)


def test_level_eps_is_decided_by_net_income(tmp_path):
    rows = [
        ["", ("Three Months Ended March 31,", 2)],
        ["", "2008", "2007"],
        ["Net income", "1,511", "1,607"],
        ["Diluted earnings per share", "0.16", "0.16"],
    ]
    r = parse(filing(tmp_path, html(rows)))
    assert change_sign(r) == -1 and change_sign(r, tie_break=False) == 0
    assert change_sign({"eps": None}) is None


TYPED = """
<PRE>
                          SAMPLE CORPORATION
                  CONSOLIDATED STATEMENTS OF OPERATIONS
                (In thousands, except per share amounts)

                             Three Months Ended       Twelve Months Ended
                                December 31,              December 31,
                             2007         2006         2007         2006
                           --------     --------     --------     --------
Net sales                  $ 11,000     $ 10,000     $ 41,000     $ 39,000
Net income (loss)          $   (300)    $    200     $    900     $    800
                           ========     ========     ========     ========
Net income (loss) per
 common share (diluted)    $  (0.03)    $   0.02     $   0.09     $   0.08
</PRE>
"""


def test_typewriter_table_with_a_label_on_two_lines(tmp_path):
    r = parse(filing(tmp_path, TYPED, filed="20080215"))
    assert (r["eps"], r["eps_year_ago"], r["method"]) == (-0.03, 0.02, "table:diluted")
    assert (r["net_income"], r["net_income_year_ago"]) == (-300, 200)


@pytest.mark.parametrize(
    ("text", "want"),
    [
        (
            "Net income for the first quarter of 2008 was $8.7 million, or $0.18 per diluted share, compared "
            "to $21.7 million, or $0.40 per diluted share, in the first quarter of 2007.",
            (0.18, 0.40),
        ),
        (
            "The Company reported a net loss of $5.6 million (or $0.29 per share) for the quarter ended "
            "March 31, 2008, compared to a net loss of $10.3 million (or $0.66 per share) in the same "
            "quarter of the prior year.",
            (-0.29, -0.66),
        ),
        (
            "Net income for the first quarter was $5 million, or 12 cents per diluted share, compared to "
            "a net loss of $2 million, or 5 cents per diluted share, in the year-ago quarter.",
            (0.12, -0.05),
        ),
    ],
)
def test_sentences(tmp_path, text, want):
    r = parse(filing(tmp_path, f"<html><p>{text}</p></html>"))
    assert (r["eps"], r["eps_year_ago"]) == want and r["method"].startswith("text:")


@pytest.mark.parametrize(
    "text",
    [
        "Net income for the first quarter was $0.47 per share, compared to $0.05 per share for the quarter "
        "ended December 31, 2007.",
        "Net income for the six months ended March 31, 2008 was $0.47 per share, compared to $0.05 per share "
        "in the same period last year.",
        "Adjusted earnings for the first quarter were $0.47 per share, compared to $0.05 a year ago.",
        "We expect first quarter net income of $0.47 per share, compared to $0.45 per share a year ago.",
        "Net income for the first quarter was $0.47 per share.",
    ],
)
def test_sentences_that_must_be_refused(tmp_path, text):
    r = parse(filing(tmp_path, f"<html><p>{text}</p></html>"))
    assert r["eps"] is None and r["method"] is None and r["reason"]


def test_empty_documents(tmp_path):
    assert parse(filing(tmp_path, ""))["method"] is None
    assert parse(filing(tmp_path, "<html><p>Sales rose 3 percent.</p></html>"))["confidence"] == 0.0


def test_small_pieces():
    assert number("(0.05)")[1] == -0.05 and number("$ 1,234")[1] == 1234
    assert duration("Thirteen Weeks Ended")[0] == 3 and duration("Year Ended")[0] == 12
    assert duration("Six Months Ended")[0] == 6
    p = period("Quarter Ended March 31, 2008")
    assert (p.dur, p.y, p.m, p.d) == (3, 2008, 3, 31)
    assert narrative([], "20080501") is None
