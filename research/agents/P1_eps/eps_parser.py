"""Read quarterly EPS, this year's and last year's, from an earnings press release (8-K, exhibit 99).

parse(path) opens one gzip file written by research/datasets/sec_press.py and returns a dict:
  eps, eps_year_ago                GAAP earnings per share of the quarter just ended and of the same quarter a
                                   year earlier, both printed in the same row of the same document
  net_income, net_income_year_ago  of the same quarters, in the units printed (dollars, thousands, millions)
  period_end                       'YYYY-MM-DD', 'YYYY-MM' or None
  method                           table:<kind>, table:<kind>:sum, table:<kind>:continuing, text:<kind>,
                                   net_income:table or None. <kind> is diluted, both (basic and diluted),
                                   plain (not stated) or basic. sum = continuing plus discontinued operations,
                                   where no total is printed. continuing = no total and nothing to add.
  confidence                       0 to 1, a rule-based rank and not a probability, see `confidence`
  reason                           short text: label read and checks passed, or why nothing was read
Nothing is guessed: if the columns or rows are ambiguous the fields are None.

change_sign(result) gives +1, 0 or -1 for the year-on-year change (net income decides when EPS is level).

How it works: both HTML tables and typewriter tables become rows of cells with a horizontal position. Header
rows give every column a duration (3 = one quarter, else longer), a period end and a year. The current quarter
is the latest quarter column, the comparison is the quarter column about one year earlier, never simply the
neighbour. Rows are read with their section heading ("Diluted earnings per share:" over "Net income"). Every
pair is checked against the net income row of the same columns. Sentences are only used when no table can be
read.

usage: python eps_parser.py <file.gz> [...]
"""

from __future__ import annotations

import gzip
import json
import math
import re
import sys
from dataclasses import dataclass, field
from typing import NamedTuple

import lxml.html
from lxml import etree

# ---------------------------------------------------------------- documents -> lines of cells


class Cell(NamedTuple):
    x0: int
    x1: int
    text: str


class Line(NamedTuple):
    cells: list[Cell]
    table: int  # 0 = running text, else number of the HTML table
    mono: bool  # positions are characters, not grid columns


BLOCK = {
    "p",
    "div",
    "br",
    "tr",
    "li",
    "ul",
    "ol",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "td",
    "th",
    "table",
    "hr",
    "center",
    "blockquote",
    "title",
    "dt",
    "dd",
    "section",
    "page",
}
FOOT = re.compile(r"\s*[(\[]?\s*(?:\d{1,2}|[a-zA-Z]|\*+|[†‡§#])(?:\s*,\s*(?:\d|[a-z]))*\s*[)\]]?\s*")
DASHES = re.compile("[\u2010-\u2015\u2212\u00ad\u0096\u0097]")
CHARS = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u0092": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u0093": '"',
        "\u0094": '"',
        "\u2002": "\u00a0",
        "\u2003": "\u00a0",
        "\u2009": "\u00a0",
        "\u200b": None,
        "\ufeff": None,
        "\u00b7": ".",
        "\u2026": "...",
    }
)


C1 = {k: bytes([k]).decode("cp1252", errors="ignore") or None for k in range(0x80, 0xA0)}  # &#149; and so on


def clean(s: str) -> str:
    return DASHES.sub("-", s.translate(C1).translate(CHARS))


def documents(path: str) -> tuple[str, list[tuple[str, str]]]:
    """Filing date (YYYYMMDD or '') and the readable parts as (type, body)."""
    raw = gzip.open(path).read()
    try:
        s = raw.decode("utf-8")
    except UnicodeDecodeError:
        s = raw.decode("cp1252", errors="replace")
    m = re.search(r"FILED AS OF DATE:\s*(\d{8})", s[:20000])
    out = []
    for d in re.findall(r"<DOCUMENT>(.*?)</DOCUMENT>", s, re.S):
        t = re.search(r"<TYPE>([^\s<]+)", d)
        i = d.find("<TEXT>")
        body = d[i + 6 :] if i >= 0 else d
        if re.search(r"^\s*(?:<PDF>|begin \d{3} )", body[:300], re.M):
            continue
        out.append((t.group(1).upper() if t else "", re.sub(r"</TEXT>\s*$", "", body.rstrip())))
    return (m.group(1) if m else ""), out


def _is_foot(el) -> bool:
    if el.tag == "sup" or "super" in (el.get("style") or "").lower():
        return bool(FOOT.fullmatch("".join(el.itertext()) or " "))
    return False


def _text(el) -> str:
    """Text of a cell; line breaks and paragraphs become spaces, raised footnote marks are dropped."""
    if len(el) == 0:
        return clean(el.text or "").replace("\u00a0", " ")
    out: list[str] = []
    walk = etree.iterwalk(el, events=("start", "end"))
    for ev, e in walk:
        if ev == "start":
            if e is not el and e.tag in BLOCK:
                out.append(" ")
            if e is not el and _is_foot(e):
                out.append(" ")
                walk.skip_subtree()
            elif e.text:
                out.append(e.text)
        elif e is not el and e.tail:
            out.append((" " if e.tag in BLOCK else "") + e.tail)
    return clean("".join(out)).replace("\u00a0", " ")


def _int(s: str | None) -> int:
    m = re.match(r"\s*(\d+)", s or "")
    return min(max(int(m.group(1)), 1), 60) if m else 1


def grid(table, no: int) -> list[Line]:
    out, carry = [], {}
    for tr in table.iter("tr"):
        x, cells = 0, []
        for td in tr.iterchildren("td", "th"):
            while carry.get(x, 0) > 0:
                x += 1
            span, rows = _int(td.get("colspan")), _int(td.get("rowspan"))
            t = " ".join(_text(td).split())
            if t:
                cells.append(Cell(x, x + span, t))
            if rows > 1:
                for k in range(x, x + span):
                    carry[k] = rows
            x += span
        carry = {k: v - 1 for k, v in carry.items() if v > 1}
        out.append(Line(cells, no, False))
    return out


GAP = re.compile(r"\s{2,}|\t+|\s*(?:\.\s?){3,}\s*|_{2,}|={2,}|-{4,}")


def text_line(s: str) -> Line:
    """A line of running or typewriter text, split where two or more blanks (or dot leaders) stand."""
    s = clean(s).replace("\u00a0", " ").expandtabs(8).rstrip()
    cells, i = [], 0
    for m in list(GAP.finditer(s)) + [None]:
        a, b = i, (m.start() if m else len(s))
        t = s[a:b]
        if t.strip():
            a += len(t) - len(t.lstrip())
            cells.append(Cell(a, a + len(t.strip()), t.strip()))
        i = m.end() if m else i
    return Line(cells, 0, True)


def html_lines(body: str, start: int) -> list[Line]:
    body = re.sub(r"<!--.*?-->|<\?xml[^>]*>", "", body, flags=re.S)
    parser = lxml.html.HTMLParser(huge_tree=True, recover=True)
    try:
        root = lxml.html.fromstring("<div>" + body + "</div>", parser=parser)
    except (etree.ParserError, etree.XMLSyntaxError, ValueError):
        return []
    out: list[Line] = []
    buf: list[str] = []
    no = start

    def flush() -> None:
        s = "".join(buf)
        buf.clear()
        if s.strip():
            out.append(text_line(s))

    def put(t: str) -> None:
        if len(re.findall(r"\n[^\n]*\S {3,}\S", t)) >= 4:  # a typewriter table without <pre>
            flush()
            out.extend(text_line(s) for s in t.splitlines())
        else:
            buf.append(re.sub(r"[ \t\r\n]+", " ", t))

    walk = etree.iterwalk(root, events=("start", "end"))
    for ev, e in walk:
        if ev == "start":
            if e.tag in BLOCK:
                flush()
            if e.tag == "table" and e.find(".//table") is None:
                no += 1
                out.extend(grid(e, no))
                walk.skip_subtree()
            elif e.tag == "pre":
                for s in "".join(e.itertext()).splitlines():
                    out.append(text_line(s))
                walk.skip_subtree()
            elif e.tag in ("script", "style", "head") or _is_foot(e):
                walk.skip_subtree()
            elif e.text:
                put(e.text)
        else:
            if e.tag in BLOCK:
                flush()
            if e.tail:
                put(e.tail)
    flush()
    return out


HTML = re.compile(r"<(?:tr|p|div|html|body|pre|font)\b", re.I)


def lines_of(body: str, start: int) -> list[Line]:
    if HTML.search(body):
        return html_lines(body, start)
    out = []
    for s in body.splitlines():
        s = re.sub(r"</?[A-Za-z][^>\n]*>", lambda m: " " * len(m.group()), s)
        s = s.replace("&nbsp;", " ").replace("&amp;", "&").replace("&#151;", "-")
        out.append(text_line(s))
    return out


# ---------------------------------------------------------------- numbers


class Item(NamedTuple):
    x0: int
    x1: int
    kind: str  # num, dash, nm, pct
    val: float
    dec: int
    raw: str


ONE = r"-?\s?(?:US|C|CDN|RMB|HK|A)?\s?[$£€¥]?\s*\(?\s*-?\s*[$£€¥]?\s*(?:\d{1,3}(?:,\s?\d{3})+|\d+)?"
ONE += r"(?:\.\s?\d+)?\s*(?:%\s?\)|\)\s?%|[%)¢])?"
NUM = re.compile(ONE)
TOKEN = re.compile(
    r"(?:[$£€¥]\s*)?\(?\s*-?\s*[$£€¥]?\s*(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+\.\d+|\.\d+|"
    r"\d+)\s*(?:%\s?\)|\)\s?%|[%)¢])?"
    r"|[$£€¥]?\s?-{1,3}(?!\S)|\b[Nn]/?[MmAa]\b"
)
OPEN = re.compile(r"(?:US|C|CDN|RMB|HK|A)?\s?[$£€¥]?\s*\(?\s*-?\s*[$£€¥]?")
TAIL = re.compile(r"\s*(?:\((?:[a-zA-Z]|\d{1,2})\)|\[(?:[a-zA-Z]|\d{1,2})\]|\*+|†)$")
NMARK = re.compile(r"(?:n\.?/?\s?[ma]\.?|nmf|n\.?\s?m\.?|\*+|not meaningful|n/c)", re.I)


def number(t: str, neg: bool = False) -> tuple[str, float, int] | None:
    """(kind, value, decimals) of a cell that holds one number, a dash or a "not meaningful" mark."""
    t = t.strip()
    s = TAIL.sub("", t)
    if s and s != t and re.search(r"\d|-", s):
        t = s
    if re.fullmatch(r"[$£€¥]?\s*\(?-{1,3}\)?\s*%?", t):
        return ("pct" if "%" in t else "dash"), 0.0, 0
    if NMARK.fullmatch(t):
        return "nm", 0.0, 0
    if not re.search(r"\d", t) or not NUM.fullmatch(t):
        return None
    m = re.search(r"(?:\d[\d,\s]*)?(?:\.\s?\d+)?(?=\D*$)", t)
    digits = re.sub(r"[,\s]", "", m.group())
    v = float(digits)
    dec = len(digits.split(".")[1]) if "." in digits else 0
    if neg or "(" in t or t.lstrip("$ ").startswith("-"):
        v = -v
    if "¢" in t:
        return "num", v / 100, dec + 2
    return ("pct" if "%" in t else "num"), v, dec


@dataclass
class Row:
    label: str
    items: list[Item]
    line: Line
    texts: list[Cell]  # non-numeric cells


def _pieces(c: Cell, mono: bool) -> list[Cell]:
    """Split a cell that holds only several numbers, or a label with numbers at its end (typewriter text)."""
    if number(c.text) or OPEN.fullmatch(c.text):
        return [c]
    toks = [m for m in TOKEN.finditer(c.text) if m.group().strip()]
    if len(toks) >= 1 and re.search(r"\d", c.text):
        k = len(toks)
        end = len(c.text)
        while k and not c.text[toks[k - 1].end() : end].strip(" $") and number(toks[k - 1].group()):
            end = toks[k - 1].start()
            k -= 1
        tail = toks[k:]
        head = c.text[:end].strip()
        money = [m for m in tail if "." in m.group() or "," in m.group() or "$" in m.group()]
        if tail and (not head or (mono and len(money) == len(tail))):
            out = [Cell(c.x0, c.x0 + end, head)] if head else []
            scale = 1 if mono else 0
            return out + [
                Cell(c.x0 + scale * m.start(), (c.x0 + m.end()) if mono else c.x1, m.group().strip())
                for m in tail
            ]
    return [c]


def to_row(ln: Line) -> Row:
    items: list[Item] = []
    texts: list[Cell] = []
    x_open, neg = None, False
    cells = [p for c in ln.cells for p in _pieces(c, ln.mono)]
    for i, c in enumerate(cells):
        t = c.text
        if re.fullmatch(r"\)?\s*%?\s*\)?|¢", t) and items and not ("%" in t and yearlike(items[-1])):
            last = items[-1]
            if "%" in t:
                items[-1] = last._replace(kind="pct", x1=c.x1)
            elif "¢" in t:
                items[-1] = last._replace(val=last.val / 100, dec=last.dec + 2)
            continue
        n = number(t, neg)
        if n and n[0] == "nm" and not (items or i > 0):
            n = None
        if n:
            items.append(Item(c.x0 if x_open is None else x_open, c.x1, *n, t))
            x_open, neg = None, False
        elif OPEN.fullmatch(t):
            x_open, neg = (c.x0 if x_open is None else x_open), "(" in t or "-" in t
        else:
            texts.append(c)
            x_open, neg = None, False
    first = items[0].x0 if items else 1 << 30
    label = " ".join(c.text for c in texts if c.x0 < first)
    return Row(label, items, ln, texts)


# ---------------------------------------------------------------- column headers


class Per(NamedTuple):
    dur: int | None = None  # 3 = one quarter; 6, 9, 12 = longer
    y: int | None = None
    m: int | None = None
    d: int | None = None
    q: int | None = None  # fiscal quarter number
    rel: int | None = None  # 0 this year, -1 last year when no year is printed
    chg: bool = False  # change column
    adj: bool = False  # adjusted, pro forma, estimate
    gaap: bool = False  # as reported


MONTHS = {k: i + 1 for i, k in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}
MON = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)(?:[a-z]{0,6})\b\.?"
D_FULL = re.compile(
    MON + r"[\s.,-]*(\d{1,2})(?:st|nd|rd|th)?\b\s*,?\s*(?:((?:19|20)\s?\d\d)\b|\'(\d\d)\b)?", re.I
)
D_MY = re.compile(MON + r"\s*[-,/ ]*\s*(?:((?:19|20)\d\d)\b|\'?(\d\d)\b)", re.I)
D_DMY = re.compile(
    r"\b(\d{1,2})[- ]" + MON + r"[- ,]*(?:((?:19|20)\d\d)|\'?(\d\d))\b(?!\s*,?\s*(?:19|20)\d\d)", re.I
)
D_NUM = re.compile(r"\b(\d{1,2})[/-](\d{1,2})[/-]((?:19|20)?\d\d)\b")
D_MON = re.compile(r"\b" + MON, re.I)
YEAR = re.compile(r"(?<![\d,.$/])((?:19|20)\d\d)(?![\d%]|,\d|\.\d)")
YY = re.compile(r"(?:\bfy|\bf|')\s?'?(\d\d)\b", re.I)
WORDN = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
}
N_MONTHS = re.compile(
    r"\b(\d{1,2}|" + "|".join(WORDN) + r")\s*[- ]?\s*(?:\(\d+\)\s*)?(?:fiscal\s+|calendar\s+)?"
    r"(?:months?|mos?\b\.?)",
    re.I,
)
N_WEEKS = re.compile(
    r"\b(\d{1,2}|(?:(?:twenty|thirty|forty|fifty)[- ]?\w*)|"
    + "|".join(WORDN)
    + r")\s*[- ]?\s*(?:\(\d+\)\s*)?(?:fiscal\s+)?weeks?",
    re.I,
)
N_QTRS = re.compile(r"\b(two|three|four|2|3|4)\s+(?:fiscal\s+)?quarters\b", re.I)
QNO = re.compile(
    r"\b(?:(first|second|third|fourth|1st|2nd|3rd|4th)\s*[- ]?\s*(?:fiscal\s+)?(?:quarter|qtr\b)|"
    r"q\s?([1-4])(?!\d)|"
    r"([1-4])\s?q(?![a-z]))",
    re.I,
)
QTR = re.compile(r"\b(?:quarters?|quarterly|qtrs?|three\s*-?\s*months?)\b", re.I)
LONG = re.compile(r"year[- ]?to[- ]?date|\bytd\b|(?:first|second)\s+half|half[- ]year|\b[12]h\b", re.I)
YEARLY = re.compile(r"\b(?:years?|annual|full[- ]year|fy|fiscal)\b", re.I)
CHG = re.compile(
    r"\bchang|varianc|%|percent|increas|decreas|\binc\.?\s?[/(]|\bdec\.?\)|growth|\bvar\b|favorable|"
    r"\b[bf]/\(?[wu]\b|"
    r"basis p|\bbps\b|vs\.?\s",
    re.I,
)
ADJ = re.compile(
    r"non-?\s?gaap|adjust|pro[- ]?\s?forma|excluding|estimate|guidance|outlook|forecast|budget|projected|"
    r"\bcore\b|\bplan\b|\blow\b|\bhigh\b|normali[sz]ed|special items|reconcil|combined|predecessor|"
    r"previously|eliminat|effect of|impact|\bspecial\b|\bbefore\b|\bcharges\b|^\W*operating\W*$",
    re.I,
)
GAAP = re.compile(
    r"(?<!non-)(?<!non )(?<!non)\bgaap\b|as reported|^\W*(?:reported|actual)\W*$|restated", re.I
)
REL0 = re.compile(r"\b(?:this|current)\s+(?:year|quarter|period)", re.I)
REL1 = re.compile(r"\b(?:last|prior|previous)\s+year|year[- ]ago", re.I)
QWORD = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4}


AGO_YEAR = re.compile(
    r"\b(?:this|current|last|prior|previous|preceding)\s+(?:fiscal\s+)?year|year[- ]ago", re.I
)


def _yy(s: str) -> int:
    n = int(re.sub(r"\s", "", s))
    return n if n > 99 else (2000 + n if n < 50 else 1900 + n)


def duration(t: str) -> tuple[int | None, int | None]:
    """(months, fiscal quarter number) named in a header text; the first explicit count wins."""
    q = QNO.search(t)
    qn = None
    if q:
        qn = QWORD.get((q.group(1) or "").lower()) or int(q.group(2) or q.group(3) or 0) or None
    if m := N_MONTHS.search(t):
        n = WORDN.get(m.group(1).lower()) or int(m.group(1) if m.group(1).isdigit() else 0)
        return (n or None), qn
    if m := N_WEEKS.search(t):
        w = m.group(1).lower()
        n = int(w) if w.isdigit() else WORDN.get(w, 30)
        return (3 if 10 <= n <= 17 else 12 if n > 45 else 9 if n > 34 else 6 if n > 17 else 1), qn
    if m := N_QTRS.search(t):
        k = m.group(1).lower()
        return 3 * (WORDN.get(k) or int(k)), None
    if LONG.search(t):
        return 6, qn
    if q or QTR.search(t):
        return 3, qn
    if YEARLY.search(AGO_YEAR.sub(" ", t)):
        return 12, None
    return None, None


def period(t: str) -> Per:
    """What one header cell says about its column."""
    dur, q = duration(t)
    y = m = d = None
    ys: set[int] = set()
    if k := D_DMY.search(t):
        d, m = int(k.group(1)), MONTHS[k.group(2).lower()]
        ys.add(_yy(k.group(3) or k.group(4)))
    elif (k := D_FULL.search(t)) and not (
        k.group(3) or k.group(4) or not re.search(r"[a-z]\.?-\d", k.group(), re.I)
    ):
        m = MONTHS[k.group(1).lower()]  # "Mar-10" is a month and a year
        ys.add(_yy(k.group(2)))
    elif k:
        if 1 <= int(k.group(2)) <= 31:
            m, d = MONTHS[k.group(1).lower()], int(k.group(2))
            if k.group(3) or k.group(4):
                ys.add(_yy(k.group(3) or k.group(4)))
    elif (k := D_NUM.search(t)) and int(k.group(1)) <= 12 and int(k.group(2)) <= 31:
        m, d = int(k.group(1)), int(k.group(2))
        ys.add(_yy(k.group(3)))
    elif k := D_MY.search(t):
        m = MONTHS[k.group(1).lower()]
        ys.add(_yy(k.group(2) or k.group(3)))
    elif len(t) < 60 and (k := D_MON.search(t)):
        m = MONTHS[k.group(1).lower()]
    ys |= {int(v) for v in YEAR.findall(t)}
    if not ys and (k := YY.search(t)):
        ys.add(_yy(k.group(1)))
    if not ys and q and (k := re.search(r"(?:q[1-4]|[1-4]q|quarter|qtr)\s*(?:fy)?[- ']*(\d\d)\b", t, re.I)):
        ys.add(_yy(k.group(1)))
    if len(ys) == 1:
        y = ys.pop()
        y = y if 1990 <= y <= 2030 else None
    rel = -1 if REL1.search(t) else 0 if REL0.search(t) else None
    gaap = bool(GAAP.search(t))
    return Per(dur, y, m, d, q, rel, bool(CHG.search(t)), bool(ADJ.search(t)) and not gaap, gaap)


def informative(p: Per) -> bool:
    return p.chg or p.adj or p.gaap or any(v is not None for v in p[:6])


class Head(NamedTuple):
    x0: int
    x1: int
    per: Per
    text: str


MULTI = re.compile(
    r"(?:"
    + MON
    + r"\s*\d{1,2}\s*,?\s*(?:(?:19|20)\d\d)?)|\b(?:19|20)\d\d\b|\b(?:three|six|nine|twelve|\d\d?)"
    r"\s+(?:months|weeks)\s+ended|%\s*change|\bchange\b",
    re.I,
)


HWORDS = re.compile(
    r"\b(?:for|the|and|of|to|in|as|ended|ending|months?|weeks?|quarters?|years?|periods?|unaudited|"
    r"fiscal|three|six|nine|"
    r"twelve|first|second|third|fourth|thirteen|restated|reported|actual|dollars|thousands|millions|"
    r"except|per|share|"
    r"amounts?|data|consolidated|condensed|statements?|income|operations|earnings|"
    + "|".join(MONTHS)
    + r")[a-z]*\b|\W|\d",
    re.I,
)


def _other_words(ln: Line) -> list[str]:
    return re.findall(r"[A-Za-z]{2,}", HWORDS.sub(" ", " ".join(c.text for c in ln.cells)))


def head_cells(ln: Line) -> list[Head]:
    out = []
    if len(ln.cells) == 1 and len(_other_words(ln)) > 4:
        return []
    for c in ln.cells:
        parts = [c]
        ms = list(MULTI.finditer(c.text)) if ln.mono else []
        same = [m for m in ms if re.search(r"\d{4}|\d{1,2}\s*,?$", m.group())]
        if (
            len(ms) >= 2
            and (len(same) == len(ms) or len(ms) > 2)
            and not re.sub(MULTI, "", c.text).strip(" ,.$%()*")
        ):
            parts = [Cell(c.x0 + m.start(), c.x0 + m.end(), m.group()) for m in ms]
        for p in parts:
            per = period(p.text)
            if informative(per):
                out.append(Head(p.x0, p.x1, per, p.text))
    dated = any(h.per.dur or h.per.y or h.per.m or h.per.q or h.per.rel is not None for h in out)
    if ln.mono and not dated and len(_other_words(ln)) > 2:
        return []  # justified running text with wide gaps, holding a word such as "changes"
    return out


PROSE = re.compile(
    r"\b(?:was|were|compared|which|that|has|have|had|today|reported|announced|we|our|approximately|due|"
    r"resulted|totaled|increased|decreased)\b",
    re.I,
)


def is_prose(ln: Line) -> bool:
    t = " ".join(c.text for c in ln.cells)
    if ln.table:
        return len(t) > 200 and len(ln.cells) <= 2
    return (
        len(t) > 160
        or (len(t) > 45 and bool(PROSE.search(t)))
        or (len(ln.cells) == 1 and t.endswith(".") and len(t) > 60)
    )


def yearlike(i: Item) -> bool:
    r = TAIL.sub("", i.raw).strip(" ()*$")
    return (
        i.kind == "num" and bool(re.fullmatch(r"(?:19[89]|20[0-3])\d", r)) and "$" not in i.raw and i.val > 0
    )


@dataclass
class Segment:
    """One header block and the rows under it."""

    heads: list[list[Head]] = field(default_factory=list)
    rows: list[Row] = field(default_factory=list)
    title: str = ""  # text just above
    table: int = 0
    doc: int = 0
    inherited: bool = False
    mono: bool = False


def segments(lines: list[Line], doc: int) -> list[Segment]:
    out: list[Segment] = []
    seg = Segment(doc=doc)
    recent: list[str] = []
    last = "none"
    table = -1
    former: list[list[Head]] = []  # header block of the last HTML table that had one
    since = 0  # lines of text after that table

    def new(inherit: bool, ln: Line) -> Segment:
        s = Segment(doc=doc, table=ln.table, title=" \n ".join(recent[-10:]), mono=ln.mono)
        if inherit and since <= 6:
            s.heads, s.inherited = former, True
        out.append(s)
        return s

    for ln in lines:
        if not any(ch.isalnum() for c in ln.cells for ch in c.text):
            continue
        if ln.table != table:
            if ln.table:  # a new HTML table: columns of the former one hold only by order
                seg = new(True, ln)
                last = "data"
            else:
                recent.clear()
                seg = new(False, ln)
                last = "none"
            table = ln.table
        since = 0 if ln.table else since + 1
        if is_prose(ln):
            since += 0 if ln.table else 5
            if not ln.table:
                recent.append(" ".join(c.text for c in ln.cells)[:300])
                last = "prose"
            continue
        row = to_row(ln)
        nums = [i for i in row.items if i.kind in ("num", "dash", "pct")]
        plain = [i for i in nums if not yearlike(i)]
        heads = head_cells(ln)
        days = [i for i in plain if i.kind == "num" and re.fullmatch(r"\d{1,2},?", i.raw.strip())]
        if heads and (not plain or (len(days) == len(plain) and len(heads) >= 2)):
            strong = len(heads) >= 2 or heads[0].per.dur or (heads[0].per.y and not row.label)
            if last == "data" and len(ln.cells) == 1 and ln.cells[0].x0 == 0 and len(_other_words(ln)) > 1:
                strong = False  # a row label such as "Weighted average shares outstanding during the quarter"
            if last in ("data", "prose", "none") and strong:
                old = seg
                seg = new(False, ln)
                if last == "data" and old.table == ln.table and old.heads and not old.inherited:
                    seg.title = old.title if not any(h.per.dur for h in heads) else seg.title
            if strong or last == "head":
                seg.heads.append(heads)
                former = seg.heads if ln.table else former
                last = "head"
                recent.append(" ".join(c.text for c in ln.cells))
                continue
        if plain:
            seg.rows.append(row)
            last = "data"
        else:
            seg.rows.append(row)
            recent.append(" ".join(c.text for c in ln.cells)[:300])
            if last == "head" and (row.items or len(row.texts) > 3):
                last = "head"
    return [s for s in out if s.rows]


# ---------------------------------------------------------------- columns of a data row


def _assign(heads: list[Head], vals: list[Item], order_only: bool) -> list[Head | None]:
    """Header cell of every value: by overlap when that is clean, else equal shares, else the nearest one."""
    k, n = len(heads), len(vals)
    if k == 1:
        return [heads[0]] * n
    if order_only:
        return [heads[i * k // n] for i in range(n)] if n % k == 0 else [None] * n
    over = [[h for h in heads if h.x0 < v.x1 and v.x0 < h.x1] for v in vals]
    used = {id(o[0]) for o in over if o}
    if all(len(o) == 1 for o in over) and (len(used) == k or (k > n and len(used) == n)):
        return [o[0] for o in over]
    if n % k == 0:
        return [heads[i * k // n] for i in range(n)]
    out: list[Head | None] = []
    for v, o in zip(vals, over, strict=True):
        if len(o) == 1:
            out.append(o[0])
            continue
        out.append(
            min(o or heads, key=lambda h: (max(h.x0 - v.x1, v.x0 - h.x1), abs(h.x0 + h.x1 - v.x0 - v.x1)))
        )
    return out


def columns(seg: Segment, vals: list[Item]) -> list[Per]:
    """Period of every value of a row; header rows are read from the lowest up, upper rows fill the gaps."""
    pers = [Per() for _ in vals]
    first = min(v.x0 for v in vals)
    for heads in reversed(seg.heads):
        dated, flags = [], []
        for h in heads:
            wide = sum(h.x0 < v.x1 and v.x0 < h.x1 for v in vals) > 1 and (h.per.dur or h.per.m)
            if any(v is not None for v in h.per[:6]) and (not h.per.chg or wide):
                dated.append(h._replace(per=h.per._replace(chg=False)))
            else:
                flags.append(h)
        body = [h for h in dated if h.x1 > first or len(heads) == 1] if not seg.inherited else dated
        side = [h for h in dated if h not in body]
        if len(dated) < len(vals) and not seg.inherited and flags:
            chg = [f for f in flags if f.per.chg]  # change columns stand beside the years
            free = [j for j, v in enumerate(vals) if not any(f.x0 < v.x1 and v.x0 < f.x1 for f in chg)]
            free = free or list(range(len(vals)))
        else:
            free = list(range(len(vals)))
        if body and free:
            got = _assign(body, [vals[j] for j in free], seg.inherited)
            own = len({id(h) for h in got}) == len(got) > 1
            for j, h in zip(free, got, strict=True):
                pers[j] = _fill(pers[j], h.per, own) if h else pers[j]
        for h in flags:
            hit = [h.x0 < v.x1 and v.x0 < h.x1 for v in vals]
            if h.per.chg and all(hit) and len(vals) > 1:
                continue  # a remark over the whole table, not a change column
            for j in range(len(vals)):
                if hit[j]:
                    pers[j] = pers[j]._replace(chg=pers[j].chg or h.per.chg, adj=pers[j].adj or h.per.adj)
        for h in side:
            pers = [_fill(p, h.per._replace(chg=False, adj=False)) for p in pers]
    return pers


def _fill(a: Per, b: Per, own: bool = False) -> Per:
    """Add what an upper header cell `b` knows. If every column has its `own` full date up there, it beats
    a fiscal year number below."""
    y = a.y if a.y is not None and not (own and a.m is None and b.m is not None and b.y is not None) else b.y
    m, d = (a.m, a.d) if a.m is not None else (b.m, b.d)
    return Per(
        a.dur if a.dur is not None else b.dur,
        y,
        m,
        d,
        a.q if a.q is not None else b.q,
        a.rel if a.rel is not None else b.rel,
        a.chg or (b.chg and b.dur is None and b.y is None),
        a.adj or b.adj,
        a.gaap or b.gaap,
    )


def title_duration(title: str) -> int | None:
    """Duration named in the lines above a table when its header names none; None if none or several."""
    found = set()
    for s in title.split("\n")[-8:]:
        if len(s) < 200 and not PROSE.search(s):
            d, _ = duration(s)
            if d and not (
                d == 12
                and re.search(r"fiscal|fy", s, re.I)
                and not re.search(r"year ended|years ended", s, re.I)
            ):
                found.add(d if d == 3 else 12)
            if d == 3 and re.search(r"twelve months|years? ended|nine months|six months|year[- ]to", s, re.I):
                found.add(12)
    return found.pop() if len(found) == 1 else None


class Pick(NamedTuple):
    cur: int
    ago: int
    explicit: bool  # duration printed in the header itself
    known: bool  # duration known at all
    end: str | None
    nq: int  # number of quarter columns


def _twice(pers: list[Per]) -> bool:
    dates = [(p.y, p.m, p.q) for p in pers if p.y and not p.chg and not p.adj]
    return len(set(dates)) < len(dates)


def pick(seg: Segment, vals: list[Item], filed: str) -> Pick | None:
    """Index of the current quarter and of the same quarter a year earlier among the values of a row."""
    pers = columns(seg, vals)
    explicit = any(p.dur for p in pers)
    known = explicit
    if not explicit:
        t = title_duration(seg.title)
        if t is not None:
            pers, known = [p._replace(dur=t) for p in pers], True
        else:
            pers = [p._replace(dur=3) for p in pers]
    if not explicit and _twice(pers):
        return None  # two durations side by side and neither is named
    qs = [
        j
        for j, p in enumerate(pers)
        if p.dur == 3 and not p.chg and not p.adj and vals[j].kind != "pct" and (p.y or p.rel is not None)
    ]
    if any(pers[j].gaap for j in qs) and any(not pers[j].gaap for j in qs):
        g = [j for j in qs if pers[j].gaap]
        qs = g if len(g) >= 2 else qs
    if len(qs) < 2:
        return None
    fy, fm = (int(filed[:4]), int(filed[4:6])) if filed else (None, None)
    ends = [pers[j].y * 12 + pers[j].m for j in qs if pers[j].y and pers[j].m]
    if fy and len(ends) == len(qs) and 7 <= max(ends) - fy * 12 - fm <= 12:
        # "Three months ended October 31" over "fiscal 2005" and "fiscal 2004", filed in November 2004
        words = seg.title + " ".join(h.text for hs in seg.heads for h in hs)
        if re.search(r"\bfiscal|\bfy", words, re.I) and not re.search(r"\bending\b", words, re.I):
            pers = [p._replace(y=p.y - 1) if p.y else p for p in pers]
    if fy:

        def ok(p: Per) -> bool:
            if p.y is None:
                return True
            if p.m is None or not known:
                return -3 <= p.y - fy <= 1
            return p.y * 12 + p.m <= fy * 12 + fm

        qs = [j for j in qs if ok(pers[j])]
    if len(qs) < 2:
        return None

    def rank(j: int) -> tuple:
        p = pers[j]
        return (p.y or 0, p.m or 0, p.q or 0, p.rel if p.rel is not None else 0)

    cur = max(qs, key=lambda j: (rank(j), -j))
    a = pers[cur]
    if fy and a.y and a.m and known and (fy * 12 + fm) - (a.y * 12 + a.m) > 7:
        return None
    if fy and a.y and a.m is None and a.y < fy - 1:
        return None
    best: list[tuple[int, int]] = []
    for j in qs:
        p = pers[j]
        if j == cur:
            continue
        if a.y is None or p.y is None:
            if a.rel == 0 and p.rel == -1:
                best.append((0, j))
            continue
        if a.q and p.q and a.q != p.q:
            continue
        if a.m and p.m:
            gap = (a.y * 12 + a.m) - (p.y * 12 + p.m)
            if 11 <= gap <= 13:
                best.append((abs(gap - 12), j))
        elif a.y - p.y == 1:
            best.append((0, j))
    if not best:
        return None
    ago = min(best)[1]
    end = f"{a.y}-{a.m:02d}" + (f"-{a.d:02d}" if a.d else "") if a.y and a.m else None
    return Pick(cur, ago, explicit, known, end, len(qs))


# ---------------------------------------------------------------- rows

PERSH = re.compile(
    r"\bper\b.{0,80}?\b(?:shares?|units?|ads|adss?|adr|stock|depositary)\b|\beps\b|per[- ]share|/\s?share",
    re.I,
)
EARN = re.compile(
    r"\bearn|\bincome\b|\bloss\b|\beps\b|\bprofit\b|net (?:increase|decrease).{0,30}net assets", re.I
)
BASIC = re.compile(r"\bbasic\b|\bprimary\b", re.I)
DILUT = re.compile(r"dilut", re.I)
SHARES = re.compile(
    r"weighted|average|shares?\s+(?:outstanding|used)|number of|used in|outstanding|denominator|"
    r"^\s*(?:common )?shares\b|equivalent shares",
    re.I,
)
NOT_EPS = re.compile(
    r"dividends?\s+(?:declared|paid|per)|distributions?\s+(?:declared|paid|per)|declared|book value|"
    r"tangible|"
    r"cash flow|\bffo\b|\baffo\b|funds from|market (?:price|value)|closing|stock price|revenues?|sales|"
    r"ebitda|"
    r"dividends? on common|^\s*(?:cash )?dividends?\b|^\s*(?:cash )?distributions?\b|net asset value|"
    r"\bnav\b|"
    r"net investment income|\bltm\b|trailing|last (?:twelve|12|four)|(?:eps|per share) (?:effect|"
    r"impact)|\bprice\b|\bhigh\b|\blow\b|yield|\bratio|percent|margin|operating income|"
    r"operating earnings|\bcash\b|return on|ebit\b|distributable|equity|unrealized|\bcapital\b|"
    r"\bassets per",
    re.I,
)
ADJROW = re.compile(
    r"non-?\s?gaap|adjusted|adjustment|pro[- ]?\s?forma|exclud|\bexcl|\bcore\b|normali[sz]ed|comparable|"
    r"ongoing|"
    r"recurring|economic|special|\bcash e|before (?!cumulative|extraordinary|accounting|effect|change)|"
    r"as if|\bwithout\b|guidance|outlook|estimate|stock[- ]based|amortiz|reconcil|\bnon-?\s?operating",
    re.I,
)
CONT = re.compile(r"continuing|before (?:cumulative|extraordinary|accounting|effect|change)", re.I)
DISC = re.compile(r"^(?!.*continuing (?:and|&) disc).*(?<!before )(?<!before income from )discontinued", re.I)
ALLIN = re.compile(r"includ\w*\s+(?:the\s+)?discontinued|continuing\s+(?:and|&)\s+discontinued", re.I)
INNER = re.compile(  # headings that may stand inside an earnings per share section
    r"\bbasic\b|dilut|continuing|discontinued|cumulative|extraordinary|accounting|net\s*\(?(?:income|"
    r"loss|earn)|"
    r"^\W*(?:earnings|income|loss|class)|common stock|holders",
    re.I,
)
PART = re.compile(
    r"discontinu|extraordinary|cumulative|accounting|(?:gain|loss) on|impairment|restructuring|\btax|"
    r"charges?\b|expense|disposal|preferred|redemption|accretion|undistributed|distributed|effect of|"
    r"non-?controlling|minority|participating|compensation|items?\b",
    re.I,
)
NET = re.compile(
    r"net\s*\(?\s*(?:income|loss|earnings|profit)|\btotal\b|(?:earnings|income|loss|"
    r"profit)\)?\s*(?:\(loss(?:es)?\)\s*)?"
    r"per\b|\beps\b",
    re.I,
)
NI = re.compile(
    r"^\W*(?:consolidated\s+|gaap\s+|reported\s+|total\s+)?net\s*\(?\s*(?:income|loss|earnings|"
    r"profit)",
    re.I,
)
NI_NOT = re.compile(
    r"\bper\b|before|adjusted|non-?\s?gaap|margin|\bcontinuing|non-?controlling|minority|percent|"
    r"% of|\bsales?\b|extinguish|investee|subsidiar|securities|"
    r"as a %|proceeds|"
    r"pro[- ]?\s?forma|exclud|discontinued|\bcore\b|ratio|allocat|\btax|interest",
    re.I,
)
REV = re.compile(r"\brevenues?\b|\bsales\b|interest income|premiums", re.I)
KINDS = {"diluted": 3.0, "both": 3.0, "plain": 2.0, "basic": 1.0}


class Cand(NamedTuple):
    kind: str
    scope: str  # total, continuing, sum (continuing plus discontinued)
    cur: Item
    ago: Item
    pick: Pick
    score: float
    seg: int
    row: int
    label: str
    checks: tuple[str, ...]


def small(i: Item) -> bool:
    return i.kind == "dash" or (i.dec in (2, 3, 4) and abs(i.val) < 2000)


def eps_like(items: list[Item]) -> bool:
    """Per-share numbers carry two to four decimals; change columns beside them may not."""
    nums = [i for i in items if i.kind == "num"]
    return bool(nums) and small(nums[0]) and 2 * sum(map(small, nums)) >= len(nums)


def _sign(v: float) -> int:
    return (v > 0) - (v < 0)


def _kind(own: str, context: str) -> str:
    for t in (own, context):
        b, d = BASIC.search(t), DILUT.search(t)
        if b and d:
            return "both"
        if d:
            return "diluted"
        if b:
            return "basic"
    return "plain"


def _scope(own: str, ctx: str, sect: str) -> str | None:
    """total, continuing or discontinued for a row of per-share numbers; None if it is not GAAP earnings."""
    has = bool(PERSH.search(own))
    if NOT_EPS.search(own) or (SHARES.search(own) and not has):
        return None
    if not has:
        if not PERSH.search(ctx) or (SHARES.search(sect) and not PERSH.search(sect)):
            return None
        if NOT_EPS.search(sect) and not NET.search(sect):
            return None
    bare = re.fullmatch(r"\W*(?:assuming |fully )?(?:basic(?: and diluted)?|diluted|dilution)\W*", own, re.I)
    if not EARN.search(own) and not EARN.search(ctx) and not bare:
        return None
    if ADJROW.search(own) or ADJROW.search(ctx if not has else (sect if PERSH.search(sect) else "")):
        return None
    if ALLIN.search(own):
        return "total"
    net = bool(re.search(r"net\s*\(?(?:income|loss|earn)", own, re.I))
    if DISC.search(own) or (DISC.search(sect) and not NET.search(own)):
        return (
            "discontinued"
            if not re.search(r"\b(?:gain|loss) (?:on|from) (?:the )?(?:sale|disposal)", own, re.I)
            else None
        )
    if CONT.search(own) or (CONT.search(sect) and not NET.search(own)):
        return "continuing"
    named = has and EARN.search(own) and (BASIC.search(own) or DILUT.search(own))
    if PART.search(own) and not net and not named:
        return None
    return "total"


class Found(NamedTuple):
    kind: str
    scope: str
    cur: Item
    ago: Item
    pick: Pick
    row: int
    label: str


def _rows(seg: Segment, filed: str, carry: str) -> tuple[list[Found], list[Found], bool, str]:
    """Per-share rows and net income rows of one block, whether it has a revenue row, and its last heading."""
    parent, sect, fresh, prev = "", "", False, ""
    if seg.inherited:  # a page break or one table per block: the heading may stand between the tables
        above = [t for t in seg.title.split(" \n ")[-3:] if len(t) < 90]
        sect = " ".join(above[-1:])
        if PERSH.search(" ".join(above)):
            parent = " ".join(above)
        elif BASIC.search(sect) or DILUT.search(sect):
            parent = carry
    found: list[Found] = []
    ni: list[Found] = []
    rev = False
    for ri, row in enumerate(seg.rows):
        vals = [i for i in row.items if i.kind != "pct"]
        if any(i.dec > 1 for i in vals):  # "(1)" beside 0.31 is a footnote mark
            vals = [i for i in vals if not re.fullmatch(r"\(\d{1,2}\)", i.raw)]
        nums = [i for i in vals if i.kind in ("num", "dash")]
        own = row.label
        if not nums:
            if own:
                sect = (sect + " " + own) if fresh else own
                fresh = True
                split = BASIC.search(parent) or DILUT.search(parent)
                if PERSH.search(sect):  # "Earnings per share, continuing" under "Diluted earnings per share:"
                    parent = (
                        sect if BASIC.search(sect) or DILUT.search(sect) or not split else f"{parent} {sect}"
                    )
                elif parent and (BASIC.search(own) or DILUT.search(own)) and not SHARES.search(own):
                    parent = re.sub(r"\bbasic\b|dilut\w+", "", parent, flags=re.I) + " " + own
                elif SHARES.search(own) or not (INNER.search(own) or len(own) < 4):
                    parent = ""
            continue
        if fresh and re.search(r"\bper(?:\s+[a-z]+){0,2}\W*$", sect, re.I) and not PERSH.search(sect):
            own = f"{sect} {own}"  # "Net income per common" / "share (basic)": a label cut into two lines
        fresh = False
        rev = rev or bool(REV.search(own))
        ctx = f"{parent} {sect}" if sect != parent else sect
        like = eps_like(nums)
        if NI.search(own) and not NI_NOT.search(own) and not (like and PERSH.search(ctx)):
            if p := _pick_row(seg, vals, filed):
                ni.append(Found("ni", "total", vals[p.cur], vals[p.ago], p, ri, own))
            continue
        if not like:
            if own.rstrip().endswith(":"):
                sect = own
            continue
        if prev and re.fullmatch(r"\W*(?:and |assuming |fully )?(?:diluted|basic|dilution)\W*", own, re.I):
            ctx = re.sub(r"basic|dilut\w+", "", prev, flags=re.I) + " " + own
            scope = _scope(own, ctx, ctx)
        else:
            scope = _scope(own, ctx, sect)
        prev = own if scope and PERSH.search(own) else ""
        p = _pick_row(seg, vals, filed) if scope else None
        if scope and p and small(vals[p.cur]) and small(vals[p.ago]):
            found.append(Found(_kind(own, ctx), scope, vals[p.cur], vals[p.ago], p, ri, own))
    found = _undiluted(found)
    return found + _sums(found), ni, rev, parent


def _undiluted(found: list[Found]) -> list[Found]:
    """Diluted rows with a dash where the basic row has a number: many issuers print no diluted loss."""
    out = []
    for f in found:
        if f.kind == "diluted" and (f.cur.kind == "dash") != (f.ago.kind == "dash"):
            for b in found:
                if b.kind == "basic" and b.scope == f.scope and b.pick == f.pick:
                    side = "cur" if f.cur.kind == "dash" else "ago"
                    if getattr(b, side).val:
                        f = f._replace(**{side: getattr(b, side)}, label=f.label + " (basic for the dash)")
                    break
        out.append(f)
    return out


def _sums(found: list[Found]) -> list[Found]:
    """Continuing plus discontinued operations where a block prints no total."""
    out = []
    for kind in KINDS:
        f = [x for x in found if x.kind == kind]
        cont = [x for x in f if x.scope == "continuing"]
        disc = [x for x in f if x.scope == "discontinued"]
        if (
            len(cont) == len(disc) == 1
            and not any(x.scope == "total" for x in f)
            and cont[0].pick == disc[0].pick
        ):
            c, d = cont[0], disc[0]
            cur = c.cur._replace(val=round(c.cur.val + d.cur.val, 4), kind="num")
            ago = c.ago._replace(val=round(c.ago.val + d.ago.val, 4), kind="num")
            out.append(Found(kind, "sum", cur, ago, c.pick, c.row, "sum of: " + c.label + " + " + d.label))
    return out


def scan(segs: list[Segment], filed: str) -> tuple[list[Cand], list[Cand]]:
    """All usable per-share rows and net income rows with a score for each."""
    eps: list[Cand] = []
    nis: list[Cand] = []
    carry = ""  # heading of the last block, for tables cut into one piece per heading
    for si, seg in enumerate(segs):
        if not seg.heads:
            continue
        found, ni, rev, carry = _rows(seg, filed, carry)
        head = " ".join(h.text for hs in seg.heads for h in hs) + " " + " ".join(seg.title.split("\n")[-4:])
        base = (2.0 if ni else 0.0) + (1.0 if rev else 0.0) - 0.5 * min(seg.doc, 3)
        if re.search(r"non-?\s?gaap|reconcil|pro[- ]?\s?forma|as adjusted|guidance|outlook", head, re.I):
            base -= 3.0
        for f in [*found, *ni]:
            if f.scope == "discontinued":
                continue
            s = (
                base
                + (2.0 if f.pick.explicit else 0.5 if f.pick.known else -2.0)
                - (1.0 if f.pick.nq > 3 else 0.0)
            )
            if f.kind == "ni":
                nis.append(
                    Cand(
                        "ni", "total", f.cur, f.ago, f.pick, s + (0.5 if found else 0), si, f.row, f.label, ()
                    )
                )
                continue
            checks = _check(f.cur, f.ago, ni, f.pick)
            s += (
                KINDS[f.kind] + {"total": 2.0, "sum": 1.5}.get(f.scope, 0.0) - (1.0 if seg.inherited else 0.0)
            )
            s += (2.0 if "sign" in checks else -4.0 if "badsign" in checks else 0.0) + ("ratio" in checks)
            eps.append(Cand(f.kind, f.scope, f.cur, f.ago, f.pick, s, si, f.row, f.label, checks))
    return eps, nis


def _pick_row(seg: Segment, vals: list[Item], filed: str) -> Pick | None:
    p = pick(seg, vals, filed) if len(vals) >= 2 else None
    if not p or vals[p.cur].kind not in ("num", "dash") or vals[p.ago].kind not in ("num", "dash"):
        return None
    return p


def _check(c: Item, a: Item, ni: list[Found], p: Pick) -> tuple[str, ...]:
    """Compare a per-share pair with the net income rows of the same table and the same columns."""
    out: list[str] = []
    good = bad = False
    for f in ni:
        nc, na = f.cur, f.ago
        if (f.pick.cur, f.pick.ago) != (p.cur, p.ago):
            continue
        same = all(_sign(x.val) == _sign(y.val) or 0.0 in (x.val, y.val) for x, y in ((c, nc), (a, na)))
        good, bad = good or same, bad or not same
        if same and c.val and a.val and nc.val and na.val and 0.4 < (nc.val / c.val) / (na.val / a.val) < 2.5:
            out.append("ratio")
    if good:
        out.append("sign")
    elif bad:
        out.append("badsign")
    return tuple(dict.fromkeys(out))


# ---------------------------------------------------------------- sentences

AMOUNT = re.compile(
    r"(?P<neg>\(?-?)\s?(?:US)?\$?\s?(?P<neg2>\(?)(?P<v>\d{0,3}\.\d{2,3}|\d{1,3}(?=\s?(?:cents|"
    r"¢)))(?P<end>\)?)\s?(?P<c>cents|¢)?,?\s*"
    r"(?:\([^)]{0,30}\)\s*)?"
    r"(?P<w>(?:per|a|for each|on a)\s+(?:[a-z-]+\s+){0,4}?(?:share|unit|"
    r"basis)\b(?:\s+on a (?:fully )?diluted basis)?|"
    r"(?=(?-i:[a-z]))(?:(?:basic|diluted|fully|and|net)\s+){1,4}(?:earnings|income|"
    r"loss)\s+per\s+(?:[a-z-]+\s+){0,3}?(?:share|unit)\b)",
    re.I,
)
AMOUNT2 = re.compile(  # "diluted earnings per share were $0.32"
    r"(?P<w>(?:(?:earnings|income|loss|\(loss\))\s+per\s+(?:[a-z-]+\s+){0,3}?(?:share|unit)|"
    r"\beps)\b(?:\s*\([a-z ]+\))?)"
    r"(?:(?!\bper\b|\d)[^$;]){0,60}?(?P<neg>\(?-?)\s?\$\s?(?P<neg2>\(?)(?P<v>\d{0,3}\.\d{2,3})(?!\d|"
    r"\s*(?:million|billion))"
    r"(?P<end>\)?)(?P<c>\s?cents)?",
    re.I,
)
BARE = re.compile(
    r"(?P<neg>\(?-?)\s?\$\s?(?P<neg2>\(?)(?P<v>\d{0,3}\.\d{2,3})(?!\d|\s*(?:million|billion|percent|"
    r"%))(?P<end>\)?)",
    re.I,
)
CMP = re.compile(r"compar|versus|\bvs\b|against|\bfrom\b|\bthan\b|while|whereas", re.I)
AGO = re.compile(
    r"year[- ]ago|year[- ]earlier|a year (?:ago|earlier)|(?:prior|last|previous|"
    r"preceding)[- ](?:fiscal[- ])?year|"
    r"(?:same|corresponding|comparable|like|similar)\s+(?:[a-z-]+\s+){0,3}?(?:period|quarter|months)",
    re.I,
)
QUARTER = re.compile(r"\bquarter\b|three[- ]months?|\b1[234][- ]weeks?\b|\bq[1-4]\b|\b[1-4]q", re.I)
NOTQ = re.compile(
    r"\b(?:six|nine|twelve|6|9|12)[- ]months?|year ended|fiscal year|year[- ]to[- ]date|full[- ]year|"
    r"for the year(?![- ](?:ago|earlier))|annual|"
    r"first half|three quarters|two quarters|for (?:19|20)\d\d\b|for fiscal (?:19|20)\d\d|weeks ended",
    re.I,
)
SOFT = re.compile(
    r"exclud|adjusted|non-?\s?gaap|pro[- ]?forma|\bbefore\b|\bcore\b|operating (?:earnings|income)|"
    r"expect|anticipat|"
    r"guidance|estimate|outlook|between|range|forecast|project(?:ed|s)|"
    r"dividend(?!s?(?: and \w+ dividends?)? on (?:the |our |its )?(?:\w+ ){0,2}preferred)|"
    r"funds from|\bffo\b|cash earnings|impact of|"
    r"charge|benefit|includ|restat|realized|appreciation|analyst|consensus|book value|normali[sz]ed|"
    r"continuing|discontinued|gain",
    re.I,
)
MONEY = re.compile(r"(\(?)\$\s?(\(?)([\d,]+(?:\.\d+)?)\)?\s*(million|billion|thousand)?", re.I)


def paragraphs(lines: list[Line], html: bool) -> list[str]:
    out, buf = [], []
    for ln in lines:
        t = " ".join(c.text for c in ln.cells)
        if html or ln.table:
            words = len(re.findall(r"[A-Za-z]{2,}", t))
            if t and (not ln.table or (len(ln.cells) <= 2 and words >= 8)):
                out.append(t)
            continue
        if t:
            buf.append(t)
        elif buf:
            out.append(" ".join(buf))
            buf = []
    return out + ([" ".join(buf)] if buf else [])


def _signword(t: str) -> int | None:
    """Last word for profit or loss in a piece of text; None if there is none, 0 if it is ambiguous."""
    m = list(
        re.finditer(r"\(loss\)|net loss|\bloss(?:es)?\b|\bincome\b|\bearn(?:ings|ed)\b|\bprofit\b", t, re.I)
    )
    if not m:
        return None
    if re.search(r"\(loss\)|\(income\)|income or loss", t, re.I):
        return 0
    return -1 if "loss" in m[-1].group().lower() else 1


def narrative(paras: list[str], filed: str) -> dict | None:
    """EPS pair from one sentence, or from two neighbours, that name the quarter and the year-ago quarter."""
    for p in paras:
        if not re.search(r"per\s|\beps\b|a share", p, re.I):
            continue
        ss = [
            s
            for s in re.split(r"(?<=[a-zA-Z0-9%)\"])\.\s+(?=[A-Z\"(])|;\s+|\s[.*-]\s(?=[A-Z])", p)
            if s.strip()
        ]
        for i, s in enumerate(ss):
            for t in (s, " ".join(ss[i : i + 2])):
                if len(t) < 700 and (r := _sentence(t, filed, t is not s)):
                    return r
    return None


def _year_ago(head: str, tail: str, filed: str) -> bool:
    """Does the text around the second amount say that it belongs to the same quarter a year earlier?"""
    if re.search(r"(?:prior|previous|preceding|last|linked|sequential) quarter", tail, re.I):
        return False
    turn = CMP.search(tail)
    h, k = D_FULL.search(head), D_FULL.search(tail, turn.end() if turn else 0)
    if h and k and abs(MONTHS[h.group(1).lower()] - MONTHS[k.group(1).lower()]) not in (0, 1, 11):
        return False
    if k and k.group(3) and filed:  # that quarter ended about a year before the filing, not three months
        months = (int(filed[:4]) - _yy(k.group(3))) * 12 + int(filed[4:6]) - MONTHS[k.group(1).lower()]
        if months < 11:
            return False
    if AGO.search(tail):
        return True
    now = [int(y) for y in YEAR.findall(head)]
    then = [int(y) for y in YEAR.findall(tail)]
    if not then or not (now or filed):
        return False
    if now:
        return min(then) == max(now) - 1
    return int(filed[:4]) - min(then) in ((1, 2) if filed[4:6] <= "04" else (1,))


def _sentence(t: str, filed: str, double: bool) -> dict | None:
    if not CMP.search(t) or not re.search(
        r"net\s*\(?(?:income|loss|earnings)|earn|\beps\b|\bloss\b", t, re.I
    ):
        return None
    ms = sorted([*AMOUNT.finditer(t), *AMOUNT2.finditer(t)], key=lambda m: m.start("v"))
    ms = [m for k, m in enumerate(ms) if k == 0 or m.start("v") != ms[k - 1].start("v")]
    if not ms:
        return None
    a, pool = ms[0], ms[1:]
    if not pool:
        pool = [m for m in BARE.finditer(t, a.end()) if CMP.search(t[a.end("v") : m.start()])][:1]
    if (
        len(ms) > 2
        and re.search(r"diluted|basic", ms[1].group("w"), re.I)
        and not CMP.search(t[a.end() : ms[1].start("v")])
    ):  # basic and diluted side by side for each period
        if len(ms) < 4:
            return None
        a, pool = (ms[1], ms[3:4]) if DILUT.search(ms[1].group("w")) else (ms[0], ms[2:3])
    amounts = sorted({m.start("v") for m in [*ms, *BARE.finditer(t)]})
    for b in pool:
        before = max([p for p in amounts if p < b.start("v")], default=0)
        after = min([p for p in amounts if p > b.start("v")], default=len(t))
        stop = re.search(r"[.;]\s+[A-Z]|$", t[b.end() : after])
        stop_at = b.end() + min(stop.start() if stop else 0, 160)
        if _year_ago(t[: a.end()] + t[a.end() : before], t[before:stop_at], filed):
            break
    else:
        return None
    zone = t[:stop_at]
    middle = t[a.end("v") : b.start("v")]
    if not CMP.search(middle) or SOFT.search(zone) or NOTQ.search(zone) or not QUARTER.search(zone):
        return None
    qs = {
        QWORD.get((m.group(1) or "").lower()) or int(m.group(2) or m.group(3) or 0)
        for m in QNO.finditer(zone)
    }
    if len(qs) > 1:
        return None
    s1 = _signword(t[: a.start("v")])
    s2 = _signword(middle)
    s2 = s1 if s2 is None else s2
    if 0 in (s1, s2) or s1 is None:
        return None

    def val(m: re.Match, s: int) -> float:
        v = float(m.group("v")) / (100 if m.groupdict().get("c") else 1)
        minus = m.group("end") and "(" in m.group("neg") + m.group("neg2")
        return -v if s < 0 or minus or "-" in m.group("neg") else v

    words = a.group("w") + b.group(0) + t[: a.start()][-60:]
    kind = (
        "both"
        if BASIC.search(words) and DILUT.search(words)
        else "diluted"
        if DILUT.search(words)
        else "plain"
    )
    kind = "basic" if kind == "plain" and BASIC.search(words) else kind
    out = {
        "eps": val(a, s1),
        "eps_year_ago": val(b, s2),
        "kind": kind,
        "text": re.sub(r"\s+", " ", zone)[:300],
    }
    n1 = [m for m in MONEY.finditer(t[: a.start("v")]) if m.group(4) or "," in m.group(3)]
    n2 = [m for m in MONEY.finditer(middle) if m.group(4) or "," in m.group(3)]
    if len(n1) == 1 and len(n2) == 1 and (n1[0].group(4) or "").lower() == (n2[0].group(4) or "").lower():
        x, y = (float(m.group(3).replace(",", "").strip(".") or 0) for m in (n1[0], n2[0]))
        out |= {"ni": math.copysign(x, s1), "ni_ago": math.copysign(y, s2)}
    return out


# ---------------------------------------------------------------- result


def _empty(reason: str) -> dict:
    return {
        "eps": None,
        "eps_year_ago": None,
        "net_income": None,
        "net_income_year_ago": None,
        "period_end": None,
        "method": None,
        "confidence": 0.0,
        "reason": reason,
    }


def best(cands: list[Cand]) -> Cand | None:
    return max(cands, key=lambda c: (c.score, -c.seg, -c.row)) if cands else None


def parse(path: str) -> dict:
    filed, docs = documents(path)
    ex = [b for t, b in docs if t.startswith("EX-99")]
    body = [b for t, b in docs if not t.startswith("EX-99")]
    out = _empty("no exhibit")
    for group, name in ((ex, "exhibit 99"), (body, "8-K body")):
        segs: list[Segment] = []
        paras: list[str] = []
        for i, b in enumerate(group):
            lines = lines_of(b, 1000 * i)
            segs += segments(lines, i)
            paras += paragraphs(lines, bool(HTML.search(b)))
        if not group:
            continue
        r = _result(segs, narrative(paras, filed), filed)
        if r["method"]:
            if name != "exhibit 99":
                r["reason"] += "; read from the 8-K body"
                r["confidence"] = round(max(r["confidence"] - (0.2 if ex else 0.0), 0.05), 2)
            return r
        out = r if out["reason"] == "no exhibit" else out
    return out


def change_sign(r: dict, tie_break: bool = True) -> int | None:
    """Sign of the year-on-year change: EPS first, net income if EPS is missing or (with tie_break) level."""
    pairs = [("eps", "eps_year_ago"), ("net_income", "net_income_year_ago")]
    out = None
    for a, b in pairs:
        if r.get(a) is None or r.get(b) is None:
            continue
        out = _sign(round(r[a] - r[b], 4))
        if out or not tie_break:
            break
    return out


def _fits(e: Cand, n: Cand) -> bool:
    """A net income pair may go with an EPS pair only if profit and loss agree in both quarters."""
    return all(not x.val or _sign(x.val) == _sign(y.val) for x, y in ((e.cur, n.cur), (e.ago, n.ago)))


def _near(x: float, y: float) -> bool:
    return abs(x - y) < 0.006


def _result(segs: list[Segment], said: dict | None, filed: str) -> dict:
    eps, nis = scan(segs, filed)
    nis = [k for k in nis if k.pick.known]
    eps = [  # a table that never names its duration counts only if a sentence confirms it
        k
        for k in eps
        if k.pick.known or (said and _near(said["eps"], k.cur.val) and _near(said["eps_year_ago"], k.ago.val))
    ]
    e, n = best(eps), best(nis)
    r = _empty("no table or sentence with a quarter and the same quarter a year earlier")
    if e:
        same = [k for k in nis if k.seg == e.seg and (k.pick.cur, k.pick.ago) == (e.pick.cur, e.pick.ago)]
        same = [k for k in same if re.search(r"attributable to|applicable to", k.label, re.I)] or same
        fit = [k for k in same if _fits(e, k)]
        n = fit[0] if fit else n if n and _fits(e, n) else None
        r |= {"eps": e.cur.val, "eps_year_ago": e.ago.val, "period_end": e.pick.end}
        r["method"] = f"table:{e.kind}" + ({"total": "", "sum": ":sum"}.get(e.scope, ":continuing"))
        r["confidence"], r["reason"] = confidence(e, eps, said)
    elif said:
        r |= {"eps": said["eps"], "eps_year_ago": said["eps_year_ago"], "method": "text:" + said["kind"]}
        r |= {"confidence": 0.5, "reason": said["text"]}
        if n and any(
            _sign(p) * _sign(q.val) < 0 for p, q in ((said["eps"], n.cur), (said["eps_year_ago"], n.ago))
        ):
            r |= {
                "eps": None,
                "eps_year_ago": None,
                "method": None,
            }  # sentence and table differ: use the table
        elif not n and "ni" in said:
            r |= {"net_income": said["ni"], "net_income_year_ago": said["ni_ago"]}
    if n:
        r |= {
            "net_income": n.cur.val,
            "net_income_year_ago": n.ago.val,
            "period_end": r["period_end"] or n.pick.end,
        }
        if r["eps"] is None:
            r |= {"method": "net_income:table", "reason": "no EPS row: " + n.label[:60]}
            r["confidence"] = 0.7 if n.pick.explicit else 0.4
    return r


def confidence(e: Cand, eps: list[Cand], said: dict | None) -> tuple[float, str]:
    """0.6 plus or minus fixed amounts per check; the values are ranks, not probabilities."""
    s, why = 0.6, []
    if "sign" in e.checks:
        s, why = s + 0.2, [*why, "sign agrees with net income"]
    if "ratio" in e.checks:
        s, why = s + 0.1, [*why, "share counts agree"]
    if "badsign" in e.checks:
        s, why = s - 0.3, [*why, "sign differs from net income"]
    if not e.pick.explicit:
        s, why = (
            s - (0.1 if e.pick.known else 0.3),
            [*why, "duration from title" if e.pick.known else "no duration"],
        )
    others = [k for k in eps if k.seg != e.seg and k.kind == e.kind and k.scope == e.scope]
    if any(abs(k.cur.val - e.cur.val) < 0.006 and abs(k.ago.val - e.ago.val) < 0.006 for k in others):
        s, why = s + 0.1, [*why, "second table agrees"]
    elif others:
        s, why = s - 0.1, [*why, "other table differs"]
    if said and _near(said["eps"], e.cur.val) and _near(said["eps_year_ago"], e.ago.val):
        s, why = s + 0.1, [*why, "text agrees"]
    elif said:
        s, why = s - 0.1, [*why, f"text says {said['eps']} and {said['eps_year_ago']}"]
    return round(min(max(s, 0.05), 0.99), 2), "; ".join([e.label[:60].strip(), *why])


if __name__ == "__main__":
    for f in sys.argv[1:]:
        print(f, json.dumps(parse(f)))
