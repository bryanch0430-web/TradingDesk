"""Read byte-range SAMPLES (never whole files) of the public GitHub mirror BenReingold/sniper-data and save them locally.
One request at a time, 0.4 s apart. No prices are in these files."""
import urllib.request,time,sys,os,json
B="https://raw.githubusercontent.com/BenReingold/sniper-data/main/"
OUT=sys.argv[1]
def rng(path,a,b):
    r=urllib.request.Request(B+path,headers={"Range":f"bytes={a}-{b}"})
    for t in range(2):
        try:
            with urllib.request.urlopen(r,timeout=25) as h: d=h.read()
            time.sleep(0.8); return d
        except (TimeoutError,OSError):
            if t: raise
            time.sleep(3)
def lines(raw,first):
    t=raw.decode('utf8','replace').split('\n'); return t[:-1] if first else t[1:-1]
def cik_slice(path,size,cik,width=60000):
    lo,hi=0,size
    while hi-lo>20000:
        m=(lo+hi)//2; l=lines(rng(path,m,m+400),False)
        c=int(l[0].split(',')[0])
        if c<cik: lo=m
        else: hi=m
    ls=lines(rng(path,max(0,lo-2000),lo+width),lo<=2000)
    return [x for x in ls if x.split(',')[0]==str(cik)]
if __name__=='__main__':
    want=sys.argv[2:]
    sizes={'earnings_dates/8k_202.csv':27935033,'fundamentals/quarters.csv':33977316,'fundamentals/press_release_2004_2011.csv':13079185}
    for p,sz in sizes.items():
        if want and not any(w in p for w in want): continue
        n=20 if '8k' in p else 12; w=100000; out=[]
        hdr=rng(p,0,200).decode().split('\n')[0]
        for i in range(n):
            a=int(i*(sz-w)/(n-1)); ls=lines(rng(p,a,a+w-1),a==0)
            out+= [f"{i},{x}" for x in ls if not x.startswith('cik,')]
        f=os.path.join(OUT,'sample_'+os.path.basename(p)); open(f,'w',encoding='utf8',newline='\n').write('slice,'+hdr+'\n'+'\n'.join(out)+'\n'); print(p,len(out),'rows sampled of about',round(len(out)*sz/(n*w)))
    if want and 'cik' not in want: sys.exit()
    chk={}
    for c in(320193,1318605):
        chk[c]=cik_slice('earnings_dates/8k_202.csv',27935033,c); print(c,len(chk[c]))
        chk[str(c)+'_q']=cik_slice('fundamentals/quarters.csv',33977316,c); print(c,'quarters',len(chk[str(c)+'_q']))
    json.dump(chk,open(os.path.join(OUT,'cik_check.json'),'w'))
