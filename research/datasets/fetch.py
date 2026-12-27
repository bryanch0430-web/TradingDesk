"""Download daily bars from Yahoo's chart API, politely (one request at a time). QQQ family is refused by rule."""
import json,sys,time,pathlib,urllib.request,urllib.error
BAN={'QQQ','TQQQ','SQQQ','QLD','QID','PSQ','QQQM','ONEQ','NDX','^NDX','^IXIC'}
SETS={'macro':'SPY EFA EEM IWM VNQ IEF TLT SHY BIL GLD SLV DBC LQD HYG TIP DIA MDY AGG'.split(),
'country':'EWA EWC EWD EWG EWH EWI EWJ EWK EWL EWM EWN EWO EWP EWQ EWS EWT EWU EWW EWY EWZ EZA FXI'.split(),
'sector':'XLB XLE XLF XLI XLK XLP XLU XLV XLY'.split(),
'industry':'SMH XBI IBB KRE KBE XHB XRT XME XOP OIH ITA IYT IYR ITB KIE GDX'.split(),
'lever':'UPRO SOXL SOXS TECL TECS FAS FAZ LABU TNA TZA ERX ERY SSO TMF TMV SPXU'.split(),
'vol':'SVXY VXX VIXY ^VIX ^VIX3M ^IRX ^GSPC ^TNX'.split()}
def main(out):
    out=pathlib.Path(out);out.mkdir(parents=True,exist_ok=True)
    for s in [x for v in SETS.values() for x in v]:
        assert s not in BAN
        f=out/f"{s.replace('^','_')}.json"
        if f.exists():continue
        u=f"https://query1.finance.yahoo.com/v8/finance/chart/{s.replace('^','%5E')}?period1=0&period2=1798329600&interval=1d&events=div%2Csplit"
        for k in range(4):
            try:
                b=urllib.request.urlopen(urllib.request.Request(u,headers={'User-Agent':'Mozilla/5.0'}),timeout=30).read();json.loads(b)['chart']['result'][0]['timestamp'];f.write_bytes(b);break
            except (urllib.error.URLError,KeyError,TypeError) as e:print(s,e,flush=True);time.sleep(45*(k+1) if '429' in str(e) else 3)
        time.sleep(.7)
    print('done',len(list(out.glob('*.json'))))
main(sys.argv[1])
