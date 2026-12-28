import pytest
pytest.skip('needs the old S&P 500 panel, which holds 2021+ prices (closed holdout)',allow_module_level=True)
"""Stock signals must not change up to day t when every price after t is scrambled."""
import numpy as np,pytest,engine as e,stocks
P=stocks.load();cut=3500;import round4 as r
@pytest.mark.parametrize('k',list(r.R))
def test_no_lookahead(k,monkeypatch):
    W0=r.R[k][1](5);g=np.random.default_rng(1);Q={a:(v.copy() if hasattr(v,'copy') else v) for a,v in P.items()};f=g.uniform(.7,1.4,Q['C'][cut+1:].shape)
    for a in('O','H','L','C','V','r','on','id','TR'):Q[a][cut+1:]*=f
    monkeypatch.setattr(r,'P',Q);monkeypatch.setattr(r,'TR',Q['TR']);monkeypatch.setattr(r,'C',Q['C']);W1=r.R[k][1](5)
    assert np.array_equal(W0[:cut+1],W1[:cut+1],equal_nan=True);assert not np.array_equal(W0,W1,equal_nan=True)
