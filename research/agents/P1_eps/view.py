"""Print the parts of a filing a person needs to read EPS by eye. It does not use the parser.

usage: python view.py <file.gz> [...]
"""

import gzip
import re
import sys

import lxml.html

KEY = re.compile(r"net \(?(?:income|loss|earn)|per (?:\w+ )?(?:share|unit)|dilut|\bbasic\b|\beps\b", re.I)
SKIP = re.compile(r"cash flows?|total assets|total liabilities", re.I)


def table_rows(tb) -> list[str]:
    out = []
    for tr in tb.iter("tr"):
        cells = [" ".join(td.text_content().split()) for td in tr if td.tag in ("td", "th")]
        s = " | ".join(c for c in cells if c)
        if s:
            out.append(re.sub(r"\| \)", ")", re.sub(r"\$ \| ", "$", s))[:170])
    return out


def show(path: str) -> None:
    b = gzip.open(path).read().decode("latin-1").replace("&nbsp;", " ")
    m = re.search(r"FILED AS OF DATE:\s*(\d+)", b)
    print("\n@@", path[-23:-3], "filed", m and m.group(1))
    n = 0
    seen: list[str] = []
    for d in re.findall(r"<DOCUMENT>(.*?)</DOCUMENT>", b, re.S):
        t = re.search(r"<TYPE>([^\s<]+)", d).group(1)
        if not t.startswith("EX-99") and "<TYPE>EX-99" in b:
            continue
        d = d[d.find("<TEXT>") + 6 :]
        if re.search(r"<tr\b", d, re.I):
            h = lxml.html.fromstring(d)
            text = re.sub(r"\s+", " ", h.text_content())
            said = [
                s for s in re.split(r"(?<=[a-z0-9)])\. (?=[A-Z])", text) if re.search(r"per .{0,20}share", s)
            ]
            for s in said[:1]:
                i = re.search(r"per .{0,20}share", s).start()
                print("  T:", s[max(0, i - 170) : i + 130])
            for tb in h.iter("table"):
                if tb.find(".//table") is not None:
                    continue
                r = table_rows(tb)
                k = [i for i, x in enumerate(r) if KEY.search(x) and len(re.findall(r"\d", x)) > 2]
                if n == 0 and not k:
                    seen.append(" / ".join(r[:3])[:150])
                if not k or len(r) < 5 or SKIP.search(" ".join(r)) or n >= 1:
                    continue
                n += 1
                for i in sorted({*range(min(4, k[0])), *k[:10], *[j - 1 for j in k[:10] if j]}):
                    print("   ", r[i])
                print("    --")
        else:
            ls = [x.rstrip() for x in d.splitlines()]
            k = [i for i, x in enumerate(ls) if KEY.search(x)]
            want = sorted({j for i in k[:9] for j in range(max(0, i - 1), i + 2)})
            head = [
                i for i, x in enumerate(ls) if re.search(r"months ended|quarter ended|weeks ended", x, re.I)
            ]
            want = sorted({*want, *[j for i in head[:6] for j in range(i, i + 4)]})
            for i in want[:26]:
                if re.search(r"\w", ls[i]):
                    print("   ", re.sub(r" {4,}", "   ", ls[i])[:150])
        if n == 0:
            t = lxml.html.fromstring("<div>" + re.sub(r"<\\?xml[^>]*>", "", d) + "</div>").text_content()
            print("  NO TABLE:", re.sub(r"\s+", " ", t)[:420], "||", seen[:4])


if __name__ == "__main__":
    for f in sys.argv[1:]:
        show(f)
