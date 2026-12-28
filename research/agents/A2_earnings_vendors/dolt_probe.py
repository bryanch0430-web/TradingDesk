"""Small read-only probes of public DoltHub SQL API, one request at a time. Saves every raw reply."""
import json, sys, time, urllib.parse, urllib.request, pathlib, hashlib
OUT = pathlib.Path(sys.argv[1]); OUT.mkdir(parents=True, exist_ok=True)
REPO = sys.argv[2]
for q in sys.argv[3:]:
    u = f"https://www.dolthub.com/api/v1alpha1/{REPO}?" + urllib.parse.urlencode({"q": q})
    try:
        r = urllib.request.urlopen(u, timeout=50).read().decode()
    except Exception as e:
        print("Q:", q, "\n  ERR", e, getattr(e, "read", lambda: b"")()[:300]); time.sleep(2); continue
    j = json.loads(r)
    (OUT / (hashlib.md5((REPO + q).encode()).hexdigest()[:10] + ".json")).write_text(r, encoding="utf-8")
    print("Q:", q, "\n  ", j.get("query_execution_status"), j.get("query_execution_message", "")[:200])
    for row in j.get("rows", [])[:80]:
        print("   ", " | ".join(f"{k}={v}" for k, v in row.items()))
    time.sleep(2)
