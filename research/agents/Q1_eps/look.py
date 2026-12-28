"""Text view of one stored filing, written without the builder's viewer or parser.

usage: python look.py <accession> [full|key] [start line] [number of lines]
"""

import gzip
import html
import pathlib
import re
import sys

W = pathlib.Path(__file__).resolve().parents[3]
DOC = re.compile(r"<DOCUMENT>(.*?)</DOCUMENT>", re.S)
KEY = re.compile(
    r"net (income|loss|earnings|\(loss|\(income|profit)|"
    r"per (common |diluted |basic |ordinary |limited |unit|share)|per$|"
    r"diluted|basic|\beps\b|discontinued|cumulative|preferred|(three|twelve|3|12|13|14|thirteen|fourteen|sixteen|"
    r"twelve)[ -]+(months?|weeks?)|quarters? ended|quarter|statements? of|unaudited|in thousands|in millions",
    re.I,
)
HEAVY = re.compile(r"per (common |diluted |basic |ordinary |limited |unit|share)|diluted|\beps\b", re.I)


def text_of(raw: str) -> str:
    """HTML to lines: a table row is one line with ' | ' between cells that hold something."""
    m = re.search(r"<TEXT>(.*)", raw, re.S | re.I)
    s = m.group(1) if m else raw
    if not re.search(r"<(html|table|div|p|font)\b", s, re.I):
        return s
    s = re.sub(r"<(script|style)\b.*?</\1>", " ", s, flags=re.S | re.I)
    s = re.sub(r"[\r\n\t]+", " ", s) if not re.search(r"<pre", s, re.I) else s

    def row(m: re.Match) -> str:
        cells = re.split(r"<t[dh]\b[^>]*>", m.group(0), flags=re.I)[1:]
        out = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", c))).strip() for c in cells]
        return "\n" + " | ".join(c for c in out if c) + "\n"

    s = re.sub(r"<tr\b.*?(?=<tr\b|</table>|\Z)", row, s, flags=re.S | re.I)
    s = re.sub(r"<(br|/p|/div|/h\d|/table|table)\b[^>]*>", "\n", s, flags=re.I)
    return html.unescape(re.sub(r"<[^>]+>", " ", s))


def lines_of(acc: str) -> list[str]:
    raw = gzip.decompress((W / f"data/research/press/test/{acc}.gz").read_bytes()).decode("latin-1")
    out = []
    for d in DOC.findall(raw):
        t = re.search(r"<TYPE>([^\s<]+)", d).group(1)
        out.append(f"##### {t}")
        for x in text_of(d).split("\n"):
            x = re.sub(r"[ \xa0]{3,}", "   ", x.replace("\xa0", " ")).rstrip()
            x = re.sub(r"[-=_]{4,}", "--", x)
            if re.search(r"\w", x):
                out.append(x.strip())
    return out


def around(x: str, width: int = 200) -> str:
    """The part of a long line around its first per-share words."""
    m = HEAVY.search(x)
    if len(x) <= width or not m:
        return x[:width]
    a = max(0, m.start() - width // 2)
    return ".." + x[a : a + width]


def key_view(ln: list[str], cap: int = 34) -> list[str]:
    """Lines around the first per-share rows that hold numbers, plus the nearest header lines."""
    start = next((i for i, x in enumerate(ln) if x.startswith("##### EX")), 0)
    num = re.compile(r"\(?\$?\s*\(?\d*\.\d\d|cents")
    hits = [i for i, x in enumerate(ln) if i > start and HEAVY.search(x) and num.search(x)]
    want: set[int] = set()
    prose = 0
    for i in hits:
        if len(want) > cap:
            break
        tabular = "|" in ln[i] or "   " in ln[i][:120]
        prose += not tabular
        if tabular or prose <= 4:
            want.add(i)
        if tabular:
            back = [j for j in range(max(start, i - 60), i) if KEY.search(ln[j]) and len(ln[j]) < 170]
            want.update(back[-9:])
            want.update(range(max(start, i - 2), min(len(ln), i + 3)))
    return [ln[start]] + [f"{i}: {around(ln[i])}" for i in sorted(want)][:cap]


if __name__ == "__main__":
    ln = lines_of(sys.argv[1])
    mode = sys.argv[2] if len(sys.argv) > 2 else "key"
    if mode == "key":
        print("\n".join(key_view(ln)))
    else:
        a = int(sys.argv[3]) if len(sys.argv) > 3 else 0
        n = int(sys.argv[4]) if len(sys.argv) > 4 else 80
        print(len(ln), "lines")
        print("\n".join(f"{i}: {ln[i]}" for i in range(a, min(a + n, len(ln)))))
