# ruff: noqa: E501
import re
import sys
from html.parser import HTMLParser


class P(HTMLParser):
    def __init__(s):
        super().__init__()
        s.o = []
        s.skip = 0

    def handle_starttag(s, t, a):
        if t in ("script", "style", "noscript", "svg"):
            s.skip += 1
        if t in ("tr", "p", "div", "li", "h1", "h2", "h3", "h4", "h5", "br", "table", "section"):
            s.o.append("\n")
        if t in ("td", "th"):
            s.o.append(" | ")
        if t == "sup":
            s.o.append("^")

    def handle_endtag(s, t):
        if t in ("script", "style", "noscript", "svg"):
            s.skip = max(0, s.skip - 1)

    def handle_data(s, d):
        if not s.skip:
            s.o.append(re.sub(r"\s+", " ", d))


p = P()
p.feed(open(sys.argv[1], encoding="utf-8", errors="replace").read())
t = "".join(p.o)
t = "\n".join(x.strip() for x in t.split("\n") if x.strip(" |"))
sys.stdout.reconfigure(encoding="utf-8")
print(t)
