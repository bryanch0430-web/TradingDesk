"""render a landscape page upright: rot.py <doc> <page> <deg> <zoom>"""
import sys
W="C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead"
sys.path.insert(0, W+"/data/research/agents/C2_modern/tools"); import pymupdf
B=W+"/data/research/agents/V_literature/"; doc,p,deg,z=sys.argv[1],int(sys.argv[2]),int(sys.argv[3]),float(sys.argv[4])
d=pymupdf.open(f"{B}pdf/{doc}/{doc}.pdf"); o=f"{B}img/{doc}_{p}_r.png"
d[p-1].get_pixmap(matrix=pymupdf.Matrix(z,z).prerotate(deg)).save(o); print(o)
