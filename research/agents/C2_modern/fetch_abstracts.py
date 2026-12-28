"""Print the abstract text of public bibliographic pages (no sec.gov, one request at a time)."""
import re, html, time, urllib.request
URLS = """https://econpapers.repec.org/RePEc:bla:joares:v:53:y:2015:i:1:p:175-220
https://econpapers.repec.org/RePEc:eee:jaecon:v:58:y:2014:i:1:p:41-58
https://econpapers.repec.org/RePEc:bla:joares:v:46:y:2008:i:3:p:661-696
https://econpapers.repec.org/RePEc:bla:joares:v:44:y:2006:i:1:p:177-205
https://econpapers.repec.org/RePEc:bla:joares:v:44:y:2006:i:5:p:849-887
https://econpapers.repec.org/RePEc:oup:rfinst:v:30:y:2017:i:12:p:4389-4436.
https://econpapers.repec.org/RePEc:now:jnlcfr:104.00000122
https://econpapers.repec.org/RePEc:cup:jfinqa:v:58:y:2023:i:3:p:968-1004_2
https://ideas.repec.org/a/eee/jbfina/v114y2020ics037842662030042x.html
https://ideas.repec.org/a/wly/coacre/v36y2019i4p2069-2092.html""".split()
for u in URLS:
    try:
        req = urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"})
        t = urllib.request.urlopen(req, timeout=40).read().decode("utf-8", "replace")
        t = re.sub(r"(?is)<(script|style).*?</\1>", " ", t)
        t = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", t)))
        i = [m.start() for m in re.finditer(r"Abstract", t)]
        print("---", u); print(t[i[0]:i[0]+1500] if i else "NO ABSTRACT FOUND; len %d" % len(t))
    except Exception as e:
        print("---", u, "ERROR", e)
    time.sleep(1)
