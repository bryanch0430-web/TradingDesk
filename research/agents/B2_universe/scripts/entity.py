"""Company chains from the upstream change log (reason 'rename'), independent of the first-word rule and the MAN list."""
import json
from collections import Counter, defaultdict
from common import *
import replica as R
iv = {(r[0], r[2]): r for r in ROWS}; end = {(r[0], r[3]): r for r in ROWS if r[3]}
rem = {}; add = {}
for c in CH:
    (rem if c['action'] == 'remove' else add)[(c['ticker'], c['date'])] = c
link = {}
for (tk, d), c in rem.items():
    if c['reason'] == 'rename' and c['related']:
        for t2 in c['related'].replace(';', ',').split(','):
            if (t2.strip(), d) in iv: link[(tk, d)] = iv[(t2.strip(), d)]; break
def forward(r):
    out = [r]
    while (out[-1][0], out[-1][3]) in link and len(out) < 12: out.append(link[(out[-1][0], out[-1][3])])
    return out
if __name__ == '__main__':
    print('reasons', Counter(c['reason'] for c in rem.values()))
    rn = [k for k, c in rem.items() if c['reason'] == 'rename']
    print('rename/domicile removals', len(rn), 'linked', len(link)); print('unlinked', [(k, rem[k]['reason'], rem[k]['related']) for k in rn if k not in link][:40])
    use = [r for r in ROWS if (not r[3] or r[3] >= '2000-01-01') and r[2] < '2021-01-01']
    nx = R.nx; false = []; missed = []; ok = 0
    for k, y in nx.items():
        if k in link:
            if link[k][0] != y[0]: false.append((k, y[0], 'truth', link[k][0]))
            else: ok += 1
        else: false.append((k, end[k][1], '->', y[0], y[1], 'reason', rem.get(k, {}).get('reason')))
    for k, y in link.items():
        if k[1] >= '2000-01-01' and k not in nx: missed.append((k[0], k[1], y[0], end[k][1], y[1]))
    print('first-word links ok', ok); print('first-word links NOT renames in log:', *false, sep='\n  '); print('rename links missed by first-word rule', len(missed))
    man = 0; notman = []
    for m in missed:
        t = m[0]; tgt = forward(iv[(m[2], m[1])])[-1][0]
        if t in R.MAN: man += 1
        notman.append((t, m[1], '->', m[2], 'final', tgt, 'MAN', R.MAN.get(t)))
    print('of which old ticker in MAN', man)
    for x in notman: print('  ', x)
