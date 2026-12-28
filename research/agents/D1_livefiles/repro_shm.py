"""Does a read-only SQLite open change desk.db-shm? Synthetic database only; the live desk.db is never opened.

Builds a WAL database whose writer dies without closing (as a killed worker leaves it), sets old file times,
then repeats the check of the 2026-12-28 rehearsal: signature, open mode=ro + backup, signature again.
"""
import hashlib, os, sqlite3, subprocess, sys, time
from pathlib import Path

base = Path(sys.argv[1]); base.mkdir(parents=True, exist_ok=True)
db = base / "desk.db"
for p in base.glob("*.db*"): p.unlink()
WRITER = """
import sqlite3, sys, os
c = sqlite3.connect(sys.argv[1]); c.execute('pragma journal_mode=wal'); c.execute('pragma wal_autocheckpoint=0')
c.execute('create table t(a, b)'); c.executemany('insert into t values(?,?)', [(i, 'x'*200) for i in range(5000)]); c.commit()
c.execute('pragma wal_checkpoint(PASSIVE)')
c.executemany('insert into t values(?,?)', [(i, 'y'*200) for i in range(5000)]); c.commit()
os._exit(1)   # killed: no clean close, so -wal and -shm stay on disk
"""
subprocess.run([sys.executable, "-I", "-c", WRITER, str(db)])
files = lambda: sorted(p for p in base.glob("desk.db*"))
sig = lambda: {p.name: (p.stat().st_size, p.stat().st_mtime_ns) for p in files()}      # same as rehearse.py
sha = lambda: {p.name: hashlib.sha256(p.read_bytes()).hexdigest()[:16] for p in files()}
old = time.time() - 2 * 86400

def trial(name, uri):
    for p in files(): os.utime(p, (old, old))
    s0, h0 = sig(), sha()
    if uri:
        src = sqlite3.connect(uri, uri=True); dst = sqlite3.connect(base / "copy.db")
        src.backup(dst); rows = dst.execute("select count(*) from t").fetchone()[0]; src.close(); dst.close()
        for p in base.glob("copy.db*"): p.unlink()
    else: rows = "-"
    s1, h1 = sig(), sha()
    print(f"\n{name}: rows read {rows}; 'live files untouched:' {s1 == s0}")
    for k in sorted(set(s0) | set(s1)):
        a, b = s0.get(k), s1.get(k)
        print(f"   {k:12} size {a and a[0]} -> {b and b[0]} | mtime {'same' if a and b and a[1] == b[1] else 'CHANGED'} | sha256 {'same' if h0.get(k) == h1.get(k) else 'CHANGED'}")

print("sqlite", sqlite3.sqlite_version, "| python", sys.version.split()[0]); print("files:", {k: v[0] for k, v in sig().items()})
trial("control, nothing opened", None)
trial("mode=ro (as in the rehearsal)", f"file:{db.as_posix()}?mode=ro")
trial("mode=ro a second time", f"file:{db.as_posix()}?mode=ro")
trial("immutable=1 (skips the WAL, so it misses recent rows)", f"file:{db.as_posix()}?immutable=1")
