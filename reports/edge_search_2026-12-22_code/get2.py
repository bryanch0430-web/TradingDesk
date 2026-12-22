import sys,json,pathlib,yfinance as yf
out=pathlib.Path(sys.argv[1]);k=sys.argv[2]
if k=='vix':
    d=yf.Ticker('^VIX').history(start='1998-01-01',end='2026-12-19');(out/'VIX.json').write_text(json.dumps([[i.date().isoformat(),float(c)] for i,c in d.Close.items()]));print('VIX',len(d))
else:
    for s in k.split(','):
        d=yf.Ticker(s).history(period='729d',interval='1h',auto_adjust=False,prepost=False)
        (out/f'{s}_1h.json').write_text(json.dumps([[i.tz_convert('America/New_York').isoformat(),float(r.Open),float(r.High),float(r.Low),float(r.Close)] for i,r in d.iterrows()]));print(s,len(d),d.index[0],d.index[-1])
