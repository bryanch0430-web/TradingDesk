import sys, pandas as pd
d=pd.read_parquet(sys.argv[1]); pd.set_option('display.width',220); pd.set_option('display.max_rows',500)
for t in sys.argv[2].split(','):
    x=d[(d.ticker==t)]; r=x[x.sess=='R'].set_index('date'); c=x[x.sess=='C'].set_index('date')
    r=r[['open','high','low','close','vol','n','m1']].join(c[['open','close','vol']],rsuffix='_16'); print(t); print(r.to_string())
