"""Look up open-access locations and abstracts of the key PEAD papers in OpenAlex (reading only, no keys, no contact data)."""
import json, sys, time, urllib.request, urllib.parse
DOIS = {
 "BallBrown1968":"10.2307/2490232","BernardThomas1989":"10.2307/2491062","BernardThomas1990":"10.1016/0165-4101(90)90008-r",
 "LivnatMendenhall2006":"10.1111/j.1475-679x.2006.00196.x","CJL1996":"10.1111/j.1540-6261.1996.tb05222.x",
 "RendlemanJonesLatane1982":"10.1016/0304-405x(82)90003-4","Mendenhall2004":"10.1086/422632",
 "DoyleLundholmSoliman2006":"10.1111/j.1475-679x.2006.00221.x","NgRusticusVerdi2008":"10.1111/j.1475-679x.2008.00290.x",
 "HirshleiferLimTeoh2009":"10.1111/j.1540-6261.2009.01501.x","DellaVignaPollet2009":"10.1111/j.1540-6261.2009.01447.x",
 "Chordia2009":"10.2469/faj.v65.n4.3","Bhushan1994":"10.1016/0165-4101(94)90009-4","BallBartov1996":"10.1016/0165-4101(96)00420-x",
 "AbarbanellBernard1992":"10.1111/j.1540-6261.1992.tb04010.x","Sadka2006":"10.1016/j.jfineco.2005.04.005",
 "NovyMarx2015":"10.3386/w20984","NovyMarxVelikov2016":"10.1093/rfs/hhv063","BattalioMendenhall2005":"10.1016/j.jfineco.2004.08.002",
 "JegadeeshLivnat2006":"10.1016/j.jacceco.2005.10.003","Martineau2022":"10.1561/104.00000122","KeRamalingegowda2005":"10.1016/j.jacceco.2005.02.002",
 "Frazzini2006":"10.1111/j.1540-6261.2006.00896.x","Foster1977":"","FOS1984":""}
out={}
for k,d in DOIS.items():
    if d: url="https://api.openalex.org/works/doi:"+urllib.parse.quote(d)
    else:
        t={"Foster1977":"Quarterly accounting data: time-series properties and predictive-ability results","FOS1984":"Earnings releases, anomalies, and the behavior of security returns"}[k]
        url="https://api.openalex.org/works?per-page=1&search="+urllib.parse.quote(t)
    try:
        r=json.load(urllib.request.urlopen(url,timeout=40))
        if "results" in r: r=r["results"][0]
    except Exception as e:
        print(k,"ERR",e); continue
    ab=r.get("abstract_inverted_index")
    if ab:
        pos=sorted((i,w) for w,l in ab.items() for i in l); ab=" ".join(w for _,w in pos)
    locs=[(l.get("pdf_url") or l.get("landing_page_url")) for l in r.get("locations",[])]
    out[k]=dict(title=r["title"],date=r["publication_date"],doi=r.get("doi"),oa=r["open_access"],abstract=ab,locations=locs)
    print("##",k,"|",r["title"],"|",r["publication_date"],"|",r["open_access"]["oa_status"],r["open_access"]["oa_url"]); print("   locs:",locs); print("   abs:",(ab or "")[:1500])
    time.sleep(0.5)
json.dump(out,open(sys.argv[1],"w"),indent=1)
