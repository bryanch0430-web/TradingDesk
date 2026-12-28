"""Read a remote Parquet file through HTTP range requests (one request at a time).
Refuses any monthly file dated 2021 or later by its name."""
import io, re, time
import requests
import pyarrow as pa, pyarrow.parquet as pq
S = requests.Session(); S.headers['User-Agent'] = 'Mozilla/5.0'
BASE = 'https://huggingface.co/datasets/mito0o852/OHLCV-1m/resolve/main/data/ohlcv_%s.parquet'
COUNT = {'req': 0, 'bytes': 0}

class RangeFile(io.RawIOBase):
    def __init__(self, url, block=1 << 20):
        self.url, self.pos, self.block, self.cache = url, 0, block, {}
        r = S.get(url, headers={'Range': 'bytes=0-0'}, timeout=60); r.raise_for_status()
        self.real = r.url; self.size = int(r.headers['Content-Range'].split('/')[1])
    def readable(self): return True
    def seekable(self): return True
    def tell(self): return self.pos
    def seek(self, o, w=0):
        self.pos = o if w == 0 else self.pos + o if w == 1 else self.size + o; return self.pos
    def read(self, n=-1):
        if n < 0: n = self.size - self.pos
        if n == 0: return b''
        a, b = self.pos, min(self.pos + n, self.size); 
        for k in range(6):
            try:
                r = S.get(self.real, headers={'Range': f'bytes={a}-{b-1}'}, timeout=(15, 25))
                if r.status_code == 206 and len(r.content) == b - a: break
                if r.status_code == 429: time.sleep(30)
            except requests.RequestException:
                pass
            time.sleep(1 + k)
            self.real = S.get(self.url, headers={'Range': 'bytes=0-0'}, timeout=30).url  # fresh signed address
        else:
            raise IOError('range request failed six times')
        COUNT['req'] += 1; COUNT['bytes'] += len(r.content)
        self.pos = b; return r.content
    def readinto(self, buf):
        d = self.read(len(buf)); buf[:len(d)] = d; return len(d)

def month(ym):
    assert re.fullmatch(r'(199\d|20[01]\d|2020)-\d\d', ym), 'closed holdout: ' + ym
    return pq.ParquetFile(pa.PythonFile(RangeFile(BASE % ym), mode='r'))
