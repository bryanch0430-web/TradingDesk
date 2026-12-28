"""V_local: at which step does a mode=ro open touch desk.db-shm? Synthetic database only. Arg: empty work dir"""
import hashlib, os, pathlib, sqlite3, subprocess, sys, time
w = pathlib.Path(sys.argv[1]); w.mkdir(parents=True, exist_ok=True); db = w / "live.db"
for p in w.glob("*.db*"): p.unlink()
code = r'''
import sqlite3, sys, os
c = sqlite3.connect(sys.argv[1], isolation_level=None); c.execute("pragma journal_mode=wal"); c.execute("pragma wal_autocheckpoint=0")
c.execute("create table t(i integer, s text)"); c.execute("begin")
c.executemany("insert into t values(?,?)", ((i, "a"*900) for i in range(13000))); c.execute("commit"); c.execute("pragma wal_checkpoint(TRUNCATE)")
c.execute("begin"); c.executemany("insert into t values(?,?)", ((i, "b"*900) for i in range(4000))); c.execute("commit"); os._exit(1)
'''
subprocess.run([sys.executable, "-I", "-c", code, str(db)])
F = [w / ("live.db" + s) for s in ("", "-wal", "-shm")]
snap = lambda: {p.name: (p.stat().st_size, p.stat().st_mtime_ns, hashlib.sha256(p.read_bytes()).hexdigest()[:12]) if p.exists() else None for p in F}
def stat(): return {p.name[7:] or "db": p.stat().st_mtime_ns if p.exists() else None for p in F}
def old():
    for p in F:
        if p.exists(): os.utime(p, (time.time() - 2e5,) * 2)
def steps(name, uri, do_backup=True):
    old(); a, s = snap(), stat(); print(f"\n{name}")
    def mark(tag):
        nonlocal s
        n = stat(); print(f"   after {tag:22} mtime moved: {[k for k in n if n[k] != s[k]] or 'none'}"); s = n
    c = sqlite3.connect(uri, uri=True); mark("connect")
    if do_backup:
        d = sqlite3.connect(w / "copy.db"); c.backup(d); mark("backup"); n = d.execute("select count(*) from t").fetchone()[0]; d.close()
    else: n = c.execute("select count(*) from t").fetchone()[0]; mark("select")
    time.sleep(1.0); c.close(); mark("close"); b = snap()
    for p in w.glob("copy.db*"): p.unlink()
    print(f"   rows {n}; content changed: {[k for k in a if (a[k] or [0]*3)[2] != (b[k] or [0]*3)[2]] or 'none'}; size changed: {[k for k in a if (a[k] or [0])[0] != (b[k] or [0])[0]] or 'none'}")
print("sqlite", sqlite3.sqlite_version, "python", sys.version.split()[0], {k: v and v[0] for k, v in snap().items()})
ro, im = f"file:{db.as_posix()}?mode=ro", f"file:{db.as_posix()}?immutable=1"
steps("1 mode=ro + backup", ro); steps("2 mode=ro + backup again", ro); steps("3 mode=ro + select", ro, False); steps("4 immutable=1 + backup", im)
steps("5 ordinary read-write open + select (what a desk process would do)", f"file:{db.as_posix()}", False)
steps("6 mode=ro on a cleanly closed database", ro, False)
