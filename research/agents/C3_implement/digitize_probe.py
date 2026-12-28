"""List vector paths and text on a PDF page (used to digitise published figures)."""
import sys, fitz
from collections import Counter
d = fitz.open(sys.argv[1]); p = d[int(sys.argv[2]) - 1]
dr = p.get_drawings()
print("drawings", len(dr), "images", len(p.get_images()))
c = Counter((str(x.get("color")), str(x.get("fill")), x["type"], len(x["items"]) > 20, x.get("dashes")) for x in dr)
for k, v in c.most_common(40): print(v, k)
for w in p.get_text("words"):
    if w[1] < 480: print([round(z, 1) for z in w[:4]], w[4])
