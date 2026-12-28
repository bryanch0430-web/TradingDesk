"""Used rows whose identity the volume-spike test cannot reach (members since before 2000 with no size-driven exit)."""
import json
from common import *
import entity as N, replica as R
L=json.load(open(OUT/'rows.json')); out=[]
for l in L:
    if not l['used']: continue
    j=N.add.get((l['ticker'],l['start']),{}).get('reason','?'); e=N.rem.get((l['ticker'],l['end']),{}).get('reason','?') if l['end'] else 'member'
    if (l['start']>='2000-04' and j not in('rename','domicile','spin-off')) or (l['end'] and l['end']<'2021' and e not in('rename','domicile','spin-off')): continue
    out.append(f"{l['ticker']}={l['company']}" + (f"[{l['best']}]" if l['best']!=l['ticker'] else ''))
print(len(out)); print('; '.join(out))
