"""Compare every tracked file with HEAD by git blob id, computed here (sha1 of 'blob <len>\\0' + bytes). Read only. Args: repo, commit"""
import collections, hashlib, os, pathlib, subprocess, sys
repo, rev = pathlib.Path(sys.argv[1]), sys.argv[2]
env = {**os.environ, "GIT_OPTIONAL_LOCKS": "0"}
out = subprocess.run(["git", "-C", str(repo), "ls-tree", "-r", "-z", rev], capture_output=True, env=env, check=True).stdout
tot, same, bad = collections.Counter(), collections.Counter(), []
for e in out.split(b"\0")[:-1]:
    meta, name = e.split(b"\t", 1); mode, kind, sha = meta.decode().split(); name = name.decode("utf-8")
    if kind != "blob": continue
    top = name.split("/")[0] if "/" in name else "(root)"; tot[top] += 1; p = repo / name
    if not p.is_file(): bad.append(("MISSING", name)); continue
    b = p.read_bytes(); h = hashlib.sha1(b"blob %d\0" % len(b) + b).hexdigest()
    if h == sha: same[top] += 1
    else: bad.append(("DIFFERS", name))
print(repo, rev, "identical", sum(same.values()), "of", sum(tot.values())); print({k: f"{same[k]}/{tot[k]}" for k in sorted(tot)}); print(bad)
