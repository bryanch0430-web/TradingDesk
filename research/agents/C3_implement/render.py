import sys, fitz
pdf, out, dpi, *pages = sys.argv[1:]
d = fitz.open(pdf)
for p in pages:
    d[int(p)-1].get_pixmap(dpi=int(dpi)).save(f"{out}_{p}.png")
