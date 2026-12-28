"""Fetch bibliographic data and abstracts from the public OpenAlex API, one request at a time."""
import sys, io, json, time, urllib.parse, requests
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
for t in sys.argv[1:]:
    if t.startswith("10."): u = "https://api.openalex.org/works/doi:" + urllib.parse.quote(t, safe="/.()-")
    else: u = "https://api.openalex.org/works?per_page=2&search=" + urllib.parse.quote(t)
    r = requests.get(u, timeout=40)
    if r.status_code != 200: print("###", t, r.status_code, r.text[:200]); time.sleep(2); continue
    j = r.json(); ws = j.get("results", [j]) if "results" in j else [j]
    for w in ws:
        ai = w.get("abstract_inverted_index") or {}
        pos = sorted((p, k) for k, v in ai.items() for p in v)
        print("###", w.get("title"), "|", w.get("publication_date"), "|", w.get("doi"))
        print("   authors:", ", ".join(a["author"]["display_name"] for a in w.get("authorships", [])))
        locs = [l.get("pdf_url") or l.get("landing_page_url") for l in (w.get("locations") or [])]
        print("   oa:", (w.get("open_access") or {}).get("oa_url"), "| locs:", [x for x in locs if x][:6])
        print("   abstract:", " ".join(k for _, k in pos)[:1900])
    time.sleep(1.2)
