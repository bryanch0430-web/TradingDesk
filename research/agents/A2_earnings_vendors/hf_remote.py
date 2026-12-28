"""Read selected columns of a public parquet by HTTP range requests (no full download, no login)."""
import io, sys, time, requests, pyarrow.parquet as pq
class Rng(io.RawIOBase):
    def __init__(s, url):
        s.s = requests.Session(); s.u = url; s.p = 0; s.n = 0
        r = s.s.get(url, headers={"Range": "bytes=0-0"}, timeout=40); r.raise_for_status()
        s.size = int(r.headers["Content-Range"].split("/")[1])
    def seekable(s): return True
    def readable(s): return True
    def tell(s): return s.p
    def seek(s, o, w=0): s.p = o if w == 0 else (s.p + o if w == 1 else s.size + o); return s.p
    def read(s, n=-1):
        if n is None or n < 0: n = s.size - s.p
        if n <= 0 or s.p >= s.size: return b""
        r = s.s.get(s.u, headers={"Range": f"bytes={s.p}-{min(s.p+n, s.size)-1}"}, timeout=60); r.raise_for_status()
        s.n += 1; s.p += len(r.content); return r.content
    def readinto(s, b): d = s.read(len(b)); b[:len(d)] = d; return len(d)
def open_pq(ds, path): return pq.ParquetFile(io.BufferedReader(Rng(f"https://huggingface.co/datasets/{ds}/resolve/main/{path}"), 1 << 16))
