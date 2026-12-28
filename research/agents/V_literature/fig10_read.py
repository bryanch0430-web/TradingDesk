"""Read Martineau Figure 10 Panel A (page 34): 2-year rolling slope of BHAR[0,60] on BHAR[0,1]. slope-1 = share of the announcement return that continues."""
import sys
sys.stdout.reconfigure(encoding="utf-8")
W="C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead"
sys.path.insert(0, W+"/data/research/agents/C2_modern/tools"); import pymupdf
p=pymupdf.open(W+"/data/research/agents/V_literature/pdf/martineau_cfr/martineau_cfr.pdf")[33]
ws=p.get_text("words")
ylab=[((w[1]+w[3])/2,float(w[4])) for w in ws if w[4] in("1.0","1.1","1.2","1.3","1.4","1.5","1.6","1.7")]
xl=[((w[0]+w[2])/2,(w[1]+w[3])/2,int(w[4])) for w in ws if w[4] in("1990","1995","2000","2005","2010","2015")]
print(ylab); print(xl[:20])
lines=[g for g in p.get_drawings() if g["type"]=="s" and len(g["items"])>=15]
for g in lines: print(len(g["items"]),[round(x,1) for x in g["rect"]],g.get("color"),round(g.get("width") or 0,2),g.get("dashes"))
print("---- values")
val=lambda y: 1.0+(213.0248-y)/ (213.0248-155.2046)*0.7
yr=lambda x,x0: 1990+(x-x0)/(80.6592-62.8307)*5
names=["full sample","all-but-microcap","microcap"]
def pts(g):
    o=[]
    for it in g["items"]:
        if it[0]=="l":
            if not o: o.append((it[1].x,it[1].y))
            o.append((it[2].x,it[2].y))
    return o
A=[g for g in lines if g["rect"].y1<225]
for i,n in enumerate(names):
    grp=A[4*i:4*i+4]; x0=[62.8307,172.5528,282.2750][i]; c=pts(grp[0]); lo=pts(grp[1]); hi=pts(grp[2])
    print(n, "check: label 1.0 text centre is assumed to sit on the tick; error below 0.02")
    print("  "," ".join(f"{yr(a,x0):.0f}:{val(b):.2f}[{val(l[1]):.2f},{val(h[1]):.2f}]" for (a,b),l,h in zip(c,lo,hi)))
    m=lambda a,b: sum(v for t,v in S if a<=t<=b)/sum(1 for t,v in S if a<=t<=b)
    S=[(round(yr(a,x0)),val(b)) for a,b in c]
    print("   mean slope 1990-2004 %.2f | 2005-2014 %.2f | 2015-end %.2f"%(m(1990,2004),m(2005,2014),m(2015,2030)))
# tick check
t=sorted({round(g["rect"].y0,2) for g in p.get_drawings() if g["rect"].width<4 and g["rect"].height<0.6 and 55<g["rect"].x0<64 and 150<g["rect"].y0<220}); print("ticks",t)
