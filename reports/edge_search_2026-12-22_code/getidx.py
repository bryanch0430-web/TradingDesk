import sys,json,pathlib,yfinance as yf
out=pathlib.Path(sys.argv[1])
# underlying 1x funds; no Nasdaq-100 products (repo rule)
for s in ['SPY','IWM','XLK','XLF','XLE','SMH','IBB','XBI','GLD','SLV','TLT']:
    d=yf.Ticker(s).history(start='1998-01-01',end='2026-12-19',auto_adjust=True,actions=False)
    b=[[i.date().isoformat(),float(r.Open),float(r.High),float(r.Low),float(r.Close),float(r.Volume)] for i,r in d.iterrows()]
    (out/f'{s}.json').write_text(json.dumps({'symbol':s,'bars':b}))
    ds=[x[0] for x in b]
    bad=sum(not(x[3]<=min(x[1],x[4])+1e-6 and x[2]>=max(x[1],x[4])-1e-6) for x in b)
    jump=[(b[i][0],round(b[i][4]/b[i-1][4]-1,3)) for i in range(1,len(b)) if abs(b[i][4]/b[i-1][4]-1)>.15]
    print(s,len(b),ds[0],ds[-1],'dup',len(ds)-len(set(ds)),'ohlc_bad',bad,'zero_vol',sum(x[5]==0 for x in b),'o==prevclose',sum(b[i][1]==b[i-1][4] for i in range(1,len(b))),'flat',sum(x[2]==x[3] for x in b),'jumps',jump[:6])
