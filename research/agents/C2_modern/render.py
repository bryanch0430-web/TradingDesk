import sys
sys.path.insert(0, r"C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead/data/research/agents/C2_modern/tools")
import fitz
D=r"C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead/data/research/agents/C2_modern"
def find(pdf, needles):
    d=fitz.open(f"{D}/papers/{pdf}.pdf")
    for n in needles:
        print(pdf,n,[i for i,p in enumerate(d) if n in p.get_text()])
    return d
def r(pdf,i,z=2.0):
    d=fitz.open(f"{D}/papers/{pdf}.pdf"); d[i].get_pixmap(matrix=fitz.Matrix(z,z)).save(f"{D}/img/{pdf}_{i}.png")
if sys.argv[1]=="find": find(sys.argv[2], sys.argv[3:])
else:
    for i in sys.argv[3:]: r(sys.argv[2], int(i))
