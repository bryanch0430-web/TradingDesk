"""Print readable text of a line range of one session transcript (read only)."""
import sys, json, re
p, a, b, cap = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
sec = re.compile(r"(?i)((?:api[_-]?key|token|secret|password)\s*[=:]\s*)[^\s\"']{6,}")
with open(p, encoding="utf-8") as fh:
    for n, line in enumerate(fh, 1):
        if n < a: continue
        if n > b: break
        try: d = json.loads(line)
        except Exception: continue
        m = d.get("message") or {}
        c = m.get("content")
        if isinstance(c, str): c = [{"type": "text", "text": c}]
        for x in c or []:
            t = x.get("type")
            if t == "text": s = "TEXT " + x["text"]
            elif t == "tool_use": s = "CALL " + "\n".join(f"{k}: {v}" for k, v in x["input"].items())
            elif t == "tool_result":
                r = x.get("content")
                s = "RESULT " + (r if isinstance(r, str) else "\n".join(y.get("text", "") for y in r or []))
            else: continue
            print(f"--- [{n}] {d.get('timestamp')} {m.get('role')}\n{sec.sub(r'\1<hidden>', s)[:cap]}")
