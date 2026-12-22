import json,pathlib,collections
S=pathlib.Path(__file__).parent/'hist'; X={'TQQQ','SQQQ','BITU','IBIT','SBIT','ETHA'}
for g in('design_hist','sealed_hist','spent_290'):
    D={f.stem:json.loads(f.read_text())['bars'] for f in (S/g/g).glob('*.json') if f.stem not in X}
    ref={b[0] for b in D['GLD']}; dup=big=miss=zero=0; ex=[]
    for s,b in D.items():
        d=[x[0] for x in b]; dup+=len(d)-len(set(d)); assert d==sorted(d)
        m=[x for x in ref if d[0]<=x<=d[-1] and x not in set(d)]; miss+=len(m)
        for i in range(1,len(b)):
            r=float(b[i][4])/float(b[i-1][4])-1
            if abs(r)>.45: big+=1; ex.append((s,b[i][0],round(r,2)))
            zero+=float(b[i][5])==0
    print(g,'funds',len(D),'dups',dup,'missing vs GLD calendar',miss,'|ret|>45%',big,ex[:12],'zero-volume bars',zero)
