"""Look at the first bytes of a remote CSV through an HTTP range request.
Rows dated 2021-01-01 or later are dropped before anything is printed (only their count is shown).
usage: python -I peek_csv.py <url> [bytes] [offset]"""
import re, sys, urllib.request
url = sys.argv[1]; n = int(sys.argv[2]) if len(sys.argv) > 2 else 20000; off = int(sys.argv[3]) if len(sys.argv) > 3 else 0
req = urllib.request.Request(url, headers={'Range': f'bytes={off}-{off+n-1}', 'User-Agent': 'Mozilla/5.0'})
with urllib.request.urlopen(req, timeout=60) as r:
    print('status', r.status, r.headers.get('Content-Range'))
    t = r.read(n).decode('utf8', 'replace').splitlines()
date = re.compile(r'(19|20)\d\d-?\d\d-?\d\d')
if off == 0: print('HEADER', t[0])
keep = drop = 0; shown = []
for row in t[1:-1]:
    m = date.search(row)
    if m and m.group(0).replace('-', '') >= '20210101': drop += 1; continue
    keep += 1; shown.append(row)
print('kept', keep, 'dropped 2021+', drop); print('\n'.join(shown[:4])); print('...'); print('\n'.join(shown[-3:]))
