"""List tool calls of all project transcripts between two UTC times (read only). Args: root, from, to, width."""
import sys, json, pathlib
root, a, b, w = pathlib.Path(sys.argv[1]), sys.argv[2], sys.argv[3], int(sys.argv[4])
rows = []
for p in root.glob("C--Users-Bryan-Documents-S3-event-research*/**/*.jsonl"):
    if p.stat().st_size == 0: continue
    with open(p, encoding="utf-8", errors="replace") as fh:
        for n, line in enumerate(fh, 1):
            if '"tool_use"' not in line: continue
            try: d = json.loads(line)
            except Exception: continue
            t = d.get("timestamp") or ""
            if not (a <= t <= b): continue
            for x in (d.get("message") or {}).get("content") or []:
                if isinstance(x, dict) and x.get("type") == "tool_use":
                    i = x["input"]; s = i.get("command") or i.get("file_path") or json.dumps(i)[:200]
                    rows.append((t, p.stem[:14], n, x["name"], s.replace("\n", " | ")[:w], "desk.db" in json.dumps(i)))
for r in sorted(rows): print(*r[:4], "LIVEDB?" if r[5] else "", r[4])
