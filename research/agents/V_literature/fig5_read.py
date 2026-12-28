"""Independent read of Martineau Figure 5: top-quintile centre line with 95% band, in % from day e to day h.
Day 0 in the paper = announcement date + next trading day."""
import sys
sys.stdout.reconfigure(encoding="utf-8")
W="C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead"
sys.path.insert(0, W+"/data/research/agents/C2_modern/tools"); import pymupdf
d=pymupdf.open(W+"/data/research/agents/V_literature/pdf/martineau_cfr/martineau_cfr.pdf"); p=d[18]
ws=p.get_text("words"); num=lambda s: float(s.replace("−","-"))
xt=[(w[0]+w[2])/2 for w in ws if w[4] in("0","20","40","60")]
yt=[((w[1]+w[3])/2,num(w[4]),w[0]) for w in ws if w[4].replace("−","-").lstrip("-").replace(".","",1).isdigit() and "." in w[4] and len(w[4])<=5+1]
titles=[(w[4],(w[0]+w[2])/2,(w[1]+w[3])/2) for w in ws if len(w[4])==9 and w[4][4] in "-–"]
def path(g):
    pts=[]
    for it in g["items"]:
        if it[0]=="l":
            if not pts: pts.append((it[1].x,it[1].y))
            pts.append((it[2].x,it[2].y))
    return pts
top=[g for g in p.get_drawings() if g["type"]=="s" and len(g["items"])>=60 and tuple(round(x,2) for x in g["color"])==(0,0.22,1.0)]
bot=[g for g in p.get_drawings() if g["type"]=="s" and len(g["items"])>=60 and tuple(round(x,2) for x in g["color"])==(0.69,0.07,0.07)]
# legend check: which colour is 'Top quintile'
for name,x,y in sorted(titles,key=lambda t:(t[2],t[1])):
    def near(gs): return [g for g in gs if g["rect"].x0-8<x<g["rect"].x1+8 and 0<((g["rect"].y0+g["rect"].y1)/2-y)<60]
    # y scale from tick labels in this row (nearest set of 9 labels below title)
    ys=sorted([(yy,v) for yy,v,_ in yt if -5<yy-y<75])
    n=len(ys); mx=sum(a for a,_ in ys)/n; mv=sum(b for _,b in ys)/n; s=sum((a-mx)*(b-mv) for a,b in ys)/sum((a-mx)**2 for a,_ in ys)
    val=lambda yy: 100*(mv+s*(yy-mx))
    for lab,gs in(("TOP",near(top)),("BOT",near(bot))):
        gs=sorted(gs,key=lambda g:-(g.get("width") or 0)); 
        if not gs: print(name,lab,"no line"); continue
        c=path(gs[0]); x0=c[0][0]; x1=c[-1][0]; k=len(c); v=[val(b) for _,b in c]   # k points
        off=1 if k==62 else 0
        V=lambda day: v[day+off]
        lo=path(gs[1]) if len(gs)>1 else c; hi=path(gs[2]) if len(gs)>2 else c
        hb=abs(val(lo[-1][1])-val(hi[-1][1]))/2; hb20=abs(val(lo[20+off][1])-val(hi[20+off][1]))/2
        print(name,lab,"pts",k,"ticks",n,"| day0 level %.2f | d0-20 %.2f d1-20 %.2f d2-20 %.2f d5-20 %.2f d10-20 %.2f | d0-60 %.2f d1-60 %.2f d5-60 %.2f | half-band d20 %.2f d60 %.2f"%(V(0),V(20)-V(0),V(20)-V(1),V(20)-V(2),V(20)-V(5),V(20)-V(10),V(60)-V(0),V(60)-V(1),V(60)-V(5),hb20,hb))
