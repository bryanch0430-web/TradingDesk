"""Tool calls (never outputs) of every project transcript inside a UTC window whose input names desk.db or runs event_desk. Args: root from to"""
import json, pathlib, sys
n = 0
for p in pathlib.Path(sys.argv[1]).glob("C--Users-Bryan-Documents*/**/*.jsonl"):
    with open(p, encoding="utf-8", errors="replace") as fh:
        for i, l in enumerate(fh, 1):
            if '"tool_use"' not in l or '"timestamp":"2026-12-27T1' not in l: continue
            d = json.loads(l); t = d.get("timestamp", "")
            if not sys.argv[2] <= t <= sys.argv[3]: continue
            for x in (d.get("message") or {}).get("content") or []:
                if isinstance(x, dict) and x.get("type") == "tool_use":
                    n += 1; s = json.dumps(x["input"], ensure_ascii=False)
                    hit = [k for k in ("desk.db", "event_desk", "sqlite", "data/desk") if k in s]
                    print(t, p.stem[:13], i, x["name"], hit)
print("calls in window:", n)
