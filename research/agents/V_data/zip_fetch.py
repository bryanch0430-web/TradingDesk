"""Fetch ZipLime announcements/earnings metadata columns (no price column exists), cut at 2020-12-31 before writing."""
import sys, io, requests, pandas as pd, pyarrow.parquet as pq
class R(io.RawIOBase):
    def __init__(s,u): s.S=requests.Session(); s.u=u; s.p=0; s.t=0; s.z=int(s.S.get(u,headers={'Range':'bytes=0-0'},timeout=40).headers['Content-Range'].split('/')[1])
    def readable(s): return True
    def seekable(s): return True
    def tell(s): return s.p
    def seek(s,o,w=0): s.p=o if w==0 else s.p+o if w==1 else s.z+o; return s.p
    def readinto(s,b):
        n=min(len(b),s.z-s.p)
        if n<=0: return 0
        r=s.S.get(s.u,headers={'Range':f'bytes={s.p}-{s.p+n-1}'},timeout=60); r.raise_for_status(); b[:len(r.content)]=r.content; s.p+=len(r.content); s.t+=len(r.content); return len(r.content)
O=sys.argv[1]
for nm in('announcements','earnings'):
    f=R(f'https://huggingface.co/datasets/ZipLime/earnings-calendar/resolve/main/data/{nm}/part-00000.parquet'); p=pq.ParquetFile(io.BufferedReader(f,1<<18)); c=p.schema_arrow.names; print(nm,f.z,p.metadata.num_rows,c)
    bad=[x for x in c if any(k in x.lower() for k in('price','return','close','open','ret'))]; print('price-like columns',bad)
    d=p.read(columns=[x for x in c if x not in bad]).to_pandas(); d=d[pd.to_datetime(d.announced_date_et)<'2021-01-01']; d.to_parquet(f'{O}/zip_{nm}.parquet'); print(len(d),f.t); print(d.head(2).T.to_string())
