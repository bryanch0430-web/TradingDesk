"""Independent DoltHub checks, one request at a time. Period ends <=2020-09-30 only (so nothing announced in 2021)."""
import sys, json, time, urllib.parse, requests
def q(s,to=55):
    for k in range(2):
        try:
            r=requests.get('https://www.dolthub.com/api/v1alpha1/post-no-preference/earnings/master',params={'q':s},timeout=to); j=r.json(); time.sleep(1.5); return j.get('rows'), j.get('query_execution_status'), j.get('query_execution_message','')[:150]
        except Exception as e: err=repr(e)[:120]; time.sleep(3)
    return None,'ERR',err
if __name__=='__main__':
    for s in sys.argv[1:]:
        r,a,b=q(s); print('Q',s,'\n ',a,b); [print('   ',x) for x in (r or [])[:60]]
