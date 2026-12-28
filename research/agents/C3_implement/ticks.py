import sys, io, fitz
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
p = fitz.open(sys.argv[1])[int(sys.argv[2]) - 1]
for d in p.get_drawings():
    r = d["rect"]
    if d["type"] == "fs" and d["fill"] == (0.0, 0.0, 0.0) and r.height < 1 and r.x0 < 112:
        print("ytick", round(r.x0, 2), round(r.x1, 2), round((r.y0 + r.y1) / 2, 2))
    if d["type"] == "s" and d.get("color") == (0.0, 0.0, 0.0) and r.x0 < 260: print("axis", [round(v, 2) for v in r])
for w in p.get_text("words"):
    if w[0] < 106 and w[1] < 480: print("label", w[4], round((w[1] + w[3]) / 2, 2), [round(v,1) for v in w[:4]])
