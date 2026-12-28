"""Digitise quintile lines of Martineau (2021 draft) Figures 5 and 8 from the PDF vector paths.

Each panel: y axis has labelled ticks; x axis runs from day 0 to day 60. We map path points to
(day, BHAR) using the tick marks, then report BHAR at day 0,1,5,10,20,30,40,60 per quintile.
Reads a published figure only; no price data is used.
"""
import sys, io, fitz
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
pdf, page, ymax, ystep = sys.argv[1], int(sys.argv[2]), float(sys.argv[3]), float(sys.argv[4])
p = fitz.open(pdf)[page - 1]
dr = p.get_drawings()
def rgb(c): return tuple(round(x, 2) for x in c) if c else None
names = {(0.0, 0.22, 1.0): "Q5 top", (0.0, 0.7, 0.91): "Q4", (0.0, 0.75, 0.2): "Q3",
         (0.91, 0.46, 0.0): "Q2", (0.69, 0.07, 0.07): "Q1 bottom"}
def pts(d):
    out = []
    for it in d["items"]:
        if it[0] == "l": out += [it[1], it[2]]
        elif it[0] == "c": out += [it[1], it[4]]
    return [(q.x, q.y) for q in out]
# panel boxes = white filled rectangles without stroke
boxes = [d["rect"] for d in dr if d["type"] == "f" and rgb(d["fill"]) == (1.0, 1.0, 1.0) and d["rect"].width > 80 and d["rect"].width < 200]
boxes = [b for b in boxes if b.height > 30]
lines = [(names.get(rgb(d["color"])), pts(d)) for d in dr if d["type"] == "s" and rgb(d.get("color")) in names and len(d["items"]) > 20 and not str(d.get("dashes")).startswith("[ .26")]
titles = [w for w in p.get_text("words")]
def ticks(b):
    # small horizontal tick marks left of the box
    ys = []
    for d in dr:
        r = d["rect"]
        if d["type"] == "fs" and rgb(d["fill"]) == (0, 0, 0) and abs(r.x1 - b.x0) < 4 and r.height < 1 and b.y0 - 2 <= r.y0 <= b.y1 + 2:
            ys.append((r.y0 + r.y1) / 2)
    return sorted(set(round(y, 2) for y in ys))
print("boxes", len(boxes), "lines", len(lines))
for b in sorted(boxes, key=lambda r: (round(r.y0 / 20), r.x0)):
    t = " ".join(w[4] for w in titles if b.x0 < (w[0] + w[2]) / 2 < b.x1 and b.y0 - 12 < w[3] < b.y0 + 3)
    ys = ticks(b)
    # y-range: linear map through the tick positions if found
    n = round(2 * ymax / ystep) + 1
    if len(ys) == n:
        y0, y1 = ys[0], ys[-1]; f = lambda y: ymax - (y - y0) / (y1 - y0) * 2 * ymax
    else:
        f = lambda y: ymax - (y - b.y0) / b.height * 2 * ymax
    print(f"\nPanel [{t}] box={[round(v,1) for v in b]} ticks={len(ys)}")
    for nm, q in lines:
        xs = [a for a, _ in q]; yy = [c for _, c in q]
        if min(xs) < b.x0 - 2 or max(xs) > b.x1 + 2 or min(yy) < b.y0 - 3 or max(yy) > b.y1 + 3: continue
        xa, xb = min(xs), max(xs)
        uniq = sorted(set((round(a, 3), round(c, 4)) for a, c in q))
        npt = len(set(a for a, _ in uniq))
        def at(day, first=-1):
            tx = xa + (day - first) / (60 - first) * (xb - xa)
            return f(min(uniq, key=lambda z: abs(z[0] - tx))[1])
        vals = {k: at(k) for k in (-1, 0, 1, 2, 5, 10, 20, 30, 40, 60)}
        print(f"  {nm:10s} n={npt:3d} " + " ".join(f"d{k}={v*100:6.2f}%" for k, v in vals.items()) +
              f" | drift 1->60 = {(vals[60]-vals[1])*100:5.2f}%  1->20 = {(vals[20]-vals[1])*100:5.2f}%")
