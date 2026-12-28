"""grep <doc> <regex> | render <doc> <page1based> [zoom] [x0 y0 x1 y1 as fractions] | rows <doc> <page> (rows rebuilt from word coordinates)"""
import sys, re, collections
W="C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead"
sys.path.insert(0, W+"/data/research/agents/C2_modern/tools")
sys.stdout.reconfigure(encoding="utf-8"); import pymupdf as fitz
B=W+"/data/research/agents/V_literature/"
cmd,doc=sys.argv[1:3]; d=fitz.open(f"{B}pdf/{doc}/{doc}.pdf")
def rows(p):
    g=collections.defaultdict(list)
    for x0,y0,x1,y1,w,*_ in d[p].get_text("words"): g[round((y0+y1)/2/3)].append((x0,w))
    return ["  ".join(w for _,w in sorted(v)) for _,v in sorted(g.items())]
if cmd=="grep":
    rx=re.compile(sys.argv[3],re.I); n=0
    for p in range(len(d)):
        t=re.sub(r"\s+"," ",d[p].get_text())
        for m in rx.finditer(t):
            print(f"[p{p+1}] ...{t[max(0,m.start()-250):m.end()+350]}..."); n+=1
            if n>=int(sys.argv[4] if len(sys.argv)>4 else 8): sys.exit()
elif cmd=="rows":
    for r in rows(int(sys.argv[3])-1): print(r)
elif cmd=="render":
    p=int(sys.argv[3]); z=float(sys.argv[4]) if len(sys.argv)>4 else 2; pg=d[p-1]; r=pg.rect; c=None
    if len(sys.argv)>8:
        a,b,e,f=map(float,sys.argv[5:9]); c=fitz.Rect(r.width*a,r.height*b,r.width*e,r.height*f)
    import os; os.makedirs(B+"img",exist_ok=True); o=f"{B}img/{doc}_{p}.png"; pg.get_pixmap(matrix=fitz.Matrix(z,z),clip=c).save(o); print(o)
