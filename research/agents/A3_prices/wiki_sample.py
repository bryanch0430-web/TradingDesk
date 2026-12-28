"""Read only the first part of the WIKI Prices zip on Kaggle as a stream (nothing stored). Keeps ticker, first date, last date, rows.
usage: wiki_sample.py out.csv max_megabytes"""
import collections, sys, time, zlib, requests
u = 'https://www.kaggle.com/api/v1/datasets/download/marketneutral/quandl-wiki-prices-us-equites'; cap = float(sys.argv[2]) * 1e6
r = requests.get(u, stream=True, timeout=60); r.raise_for_status(); it = r.iter_content(1 << 18); buf = next(it)
n = int.from_bytes(buf[26:28], 'little'); e = int.from_bytes(buf[28:30], 'little'); z = zlib.decompressobj(-15); got = len(buf); t0 = time.time()
tail = b''; agg = {}; shown = 0; chunk = buf[30 + n + e:]
while True:
    lines = (tail + z.decompress(chunk)).split(b'\n'); tail = lines.pop()
    if not shown: print(lines[0].decode()); print(lines[1].decode()); shown = 1; lines = lines[1:]
    for x in lines:
        a = x.split(b',', 2); k = a[0]; d = a[1]
        v = agg.get(k)
        if v is None: agg[k] = [d, d, 1]
        else: v[0] = min(v[0], d); v[1] = max(v[1], d); v[2] += 1
    if got > cap: break
    try: chunk = next(it)
    except StopIteration: break
    got += len(chunk)
r.close(); open(sys.argv[1], 'w').write('ticker,first,last,rows\n' + '\n'.join(f'{k.decode()},{v[0].decode()},{v[1].decode()},{v[2]}' for k, v in agg.items()))
k = list(agg); done = k[:-1]; c = collections.Counter(agg[x][1].decode()[:4] for x in done)
print('MB read', round(got / 1e6), 'sec', round(time.time() - t0), 'tickers', len(k), k[:4], k[-3:], 'last-date year', dict(sorted(c.items())))
