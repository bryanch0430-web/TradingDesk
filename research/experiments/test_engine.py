"""Checks: buy-and-hold identity, slow recomputation, no look-ahead (signals recomputed on truncated data), locked holdout, banned symbols."""
import numpy as np,pytest,engine as e,strategies as s
def test_buy_hold():
    P=e.panel(['SPY']);W=np.full((e.T,1),np.nan);W[0]=1;r=e.sim(P,W,1280)
    # cost is paid from cash, so exposure is 1 + cost (about 100.1%), not exactly 1
    # dividends: the simulator reinvests at the open, P['r'] books them at the close, so ex-dividend days are left out
    k=(np.arange(e.T)>2)&(P['DV'][:,0]==0)
    assert np.allclose(r['net'][k],P['r'][k,0],rtol=1.5e-3,atol=1e-9)
    assert abs((r['gross']-r['net']).sum()-(1/1280+2e-4))<2e-5
def test_slow_event_trades():
    P,W,_,_=s.tom(3);r=e.sim(P,W,1280);TR=P['r'][:,0]
    for a,b,j,x in r['trades'][::25]:
        g=1+P['id'][a,0]
        for t in range(a+1,b):g*=1+TR[t]
        g*=1+P['on'][b,0]
        assert abs(g-1-x-2*(1/1280+2e-4))<3e-4
ALL={**s.R1,**s.R2,**s.R3}
@pytest.mark.parametrize('k',list(ALL))
def test_no_lookahead(k,monkeypatch):
    f,p=ALL[k][1],ALL[k][2][0];_,W0,_,_=f(*p);cut=5200;orig=e.panel
    def noisy(l):
        P={a:(b.copy() if hasattr(b,'copy') else b) for a,b in orig(l).items()};g=np.random.default_rng(1)
        for a in('O','H','L','C','V','r','on','id','TR'):P[a][cut+1:]*=g.uniform(.5,1.5,P[a][cut+1:].shape)
        return P
    monkeypatch.setattr(s,'pan',lambda l:noisy(l));_,W1,_,_=f(*p)
    assert np.array_equal(W0[:cut+1],W1[:cut+1],equal_nan=True) and not np.array_equal(W0,W1,equal_nan=True) or k in('E10','G03')  # calendar-only rules never read prices
def test_guards():
    with pytest.raises(AssertionError):e.load('TQQQ')
    with pytest.raises(AssertionError):e.seg('HOLD')
