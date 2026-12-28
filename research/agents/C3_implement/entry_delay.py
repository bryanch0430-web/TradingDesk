"""Entry-delay and horizon table from the digitised Martineau (2021) top-quintile lines (published figures only)."""
import re
B = "C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead/research/agents/C3_implement/"
for f, lab in (("fig5_digitised.txt", "analyst surprise"), ("fig8_digitised.txt", "random-walk surprise")):
    print("\n" + lab); per = None; rows = {}
    for l in open(B + f, encoding="utf-8"):
        m = re.search(r"Panel \[.*?(\d{4}-\d{4})\]", l)
        if m: per = m[1]; rows[per] = []; continue
        if "Q5 top" in l:
            rows[per].append({int(a): float(b) for a, b in re.findall(r"d(-?\d+)=\s*(-?[\d.]+)%", l)})
    for per, r in rows.items():
        if not r: continue
        r.sort(key=lambda x: x[60]); v = r[len(r) // 2]          # centre line (outer ones are the 95% band edges)
        s = " ".join(f"d{e}->20 {v[20]-v[e]:5.2f} d{e}->60 {v[60]-v[e]:5.2f} |" for e in (0, 1, 2, 5, 10))
        band = (r[-1][60] - r[0][60]) / 2 if len(r) == 3 else float("nan")
        print(per, s, f"95% half-band at d60 {band:4.2f}")
