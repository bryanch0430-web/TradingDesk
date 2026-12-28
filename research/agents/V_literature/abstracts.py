"""Look up named papers by DOI (OpenAlex) or title and print title, year, venue, authors, abstract. Only papers whose DOI was already named by the agents."""
import json,sys,time,urllib.request,urllib.parse
sys.stdout.reconfigure(encoding="utf-8")
def get(u):
    try: return json.load(urllib.request.urlopen(urllib.request.Request(u,headers={"User-Agent":"python-urllib"}),timeout=40))
    except Exception as e: return {"err":str(e)}
def show(w):
    ab=w.get("abstract_inverted_index") or {}; pos=sorted((i,k) for k,v in ab.items() for i in v)
    src=((w.get("primary_location") or {}).get("source") or {}).get("display_name"); b=w.get("biblio",{})
    print("##",w.get("display_name"),"|",w.get("publication_date"),"|",src,b.get("volume"),b.get("issue"),b.get("first_page"),b.get("last_page"),"|",w.get("doi"))
    print("  ",", ".join(a["author"]["display_name"] for a in w.get("authorships",[]))); print("  ABS:"," ".join(k for _,k in pos) or "none"); print()
for a in sys.argv[1:]:
    if a.startswith("t:"):
        r=get("https://api.openalex.org/works?per_page=4&filter=title.search:"+urllib.parse.quote(a[2:]))
        if "err" in r: print(a,r["err"]); continue
        for w in r["results"]: show(w)
    else:
        w=get("https://api.openalex.org/works/doi:"+urllib.parse.quote(a,safe="/().:;-"))
        print(a,w["err"]) if "err" in w else show(w)
    time.sleep(1)
