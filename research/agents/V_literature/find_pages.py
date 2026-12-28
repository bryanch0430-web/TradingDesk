"""print page numbers where each table caption appears"""
import sys,re
W="C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead"
sys.path.insert(0, W+"/data/research/agents/C2_modern/tools"); sys.stdout.reconfigure(encoding="utf-8")
import pymupdf, glob, os
for f in sorted(glob.glob(W+"/data/research/agents/V_literature/pdf/*/*.pdf")):
    d=pymupdf.open(f); o=[]
    for i,p in enumerate(d):
        for l in p.get_text().splitlines():
            if re.match(r"\s*(Table|TABLE|Figure|Exhibit)\s+[A-Z]?\d*[IVX]*[a-z]?\s*[:.]?\s*",l) and len(l)<110: o.append(f"p{i+1}:{l.strip()[:60]}")
    print(os.path.basename(f),len(d),"pages |"," | ".join(o)[:1800]); print()
