import sys,json,pathlib,yfinance as yf
out=pathlib.Path(sys.argv[1])
for s in sys.argv[2].split(','):
    d=yf.Ticker(s).history(start='1998-01-01',end='2026-12-24',auto_adjust=True,actions=False,timeout=20)
    d=d[(d.Close>0)]
    b=[[i.date().isoformat(),float(r.Open),float(r.High),float(r.Low),float(r.Close),float(r.Volume)] for i,r in d.iterrows()]
    (out/(s.replace('^','')+'.json')).write_text(json.dumps({'symbol':s,'bars':b}))
    ds=[x[0] for x in b]; bad=sum(not(x[3]<=min(x[1],x[4])+1e-6 and x[2]>=max(x[1],x[4])-1e-6) for x in b)
    print(s,len(b),ds[0],ds[-1],'dup',len(ds)-len(set(ds)),'ohlc_bad',bad,flush=True)
