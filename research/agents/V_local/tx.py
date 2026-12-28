"""Guarded transcript reader: prints only text lines that match a pattern, and never touches transcript lines 324/333.
Args: file, regex for text lines, max chars, line numbers..."""
import json, re, sys
p, rx, cap, want = sys.argv[1], re.compile(sys.argv[2]), int(sys.argv[3]), {int(x) for x in sys.argv[4:]}
assert not want & {324, 333}
with open(p, encoding="utf-8") as fh:
    for n, line in enumerate(fh, 1):
        if n not in want: continue
        d = json.loads(line)
        c = (d.get("message") or {}).get("content")
        c = [{"type": "text", "text": c}] if isinstance(c, str) else c or []
        for x in c:
            t = x.get("type")
            s = x.get("text") if t == "text" else "\n".join(f"{k}: {v}" for k, v in x["input"].items()) if t == "tool_use" else (x["content"] if isinstance(x.get("content"), str) else "\n".join(y.get("text", "") for y in x.get("content") or [])) if t == "tool_result" else None
            if s is None: continue
            print(f"--- [{n}] {d.get('timestamp')} {t}")
            for l in s.splitlines():
                if rx.search(l): print("   ", l[:cap])
