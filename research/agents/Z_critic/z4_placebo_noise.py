"""NOISE ONLY. How large is the standard error of an 'all signals' test, with trades bunched in the same weeks?
Fake events: every S&P member gets one random date per quarter in sessions 40-59 of that quarter, i.e. between two earnings seasons.
Fake signal: top 10% by 3-day return minus the equal-weight basket. Hold 20 sessions, open to open, minus the same basket.
No earnings date is used and NO MEAN RETURN is printed, only spread and standard error. Development prices only (end 2020-12-31)."""
import pathlib, sys, warnings, numpy as np
warnings.filterwarnings('ignore')
W = pathlib.Path('C:/Users/Bryan/Documents/S3-event-research/.claude/worktrees/pead'); sys.path.insert(0, str(W/'research/agents/B2_universe/scripts'))
from common import DAYS
z = np.load(W/'data/research/agents/B2_universe/panel.npz', allow_pickle=True); A, M = z['A'], z['M']
D = np.array(DAYS); assert len(D) == len(A) and D[-1] == '2020-12-31'
i0 = int(np.searchsorted(D, '2004-12-01')); A, M, D = A[i0:], M[i0:], D[i0:]
o, c = A[..., 0], A[..., 3]; T, N = c.shape
with np.errstate(all='ignore'):
    f3 = np.full((T, N), np.nan); f3[3:] = c[3:]/c[:-3]-1                       # known at close t
    h20 = np.full((T, N), np.nan); h20[:-21] = o[21:]/o[1:-20]-1                # open t+1 to open t+21
f3[~M] = np.nan; h20[~M] = np.nan
bad = np.abs(h20) > 3; h20[bad] = np.nan
x3 = f3-np.nanmean(f3, 1, keepdims=True); x20 = h20-np.nanmean(h20, 1, keepdims=True)
q = np.array([d[:4]+str((int(d[5:7])-1)//3) for d in D]); uq = [k for k in np.unique(q) if k >= '2005']
rng = np.random.default_rng(7); Z = 1.6449+0.8416
def one(a, b, frac, skip=()):
    G = []
    for k in uq:
        if not a <= k[:4] <= b or k in skip: continue
        s = np.where(q == k)[0]; s = s[40:min(60, len(s))]; s = s[s < T-22]
        if len(s) < 10: continue
        t = rng.choice(s, N); j = np.arange(N); sig, r = x3[t, j], x20[t, j]; g = np.isfinite(sig) & np.isfinite(r)
        r, sig = r[g], sig[g]; G.append(r[sig >= np.quantile(sig, 1-frac)] if frac < 1 else r)
    n = np.array([len(g) for g in G]); m = np.array([g.mean() for g in G]); al = np.concatenate(G); mu = al.mean(); K = len(G)
    sd = al.std(ddof=1); iid = sd/np.sqrt(len(al)); cl = np.sqrt(K/(K-1)*((n*(m-mu))**2).sum())/n.sum()
    return len(al), sd, iid, cl, (cl**2/iid**2-1)/(n.mean()-1)
for a, b, sk in (('2005', '2014', ()), ('2015', '2020', ()), ('2015', '2020', ('20200',)), ('2005', '2020', ())):
    if sk: print('-- without the first quarter of 2020')
    for frac in (.1, .2):
        r = np.array([one(a, b, frac, sk) for _ in range(200)]); r = r.astype(float)
        e = np.sqrt((r[:, 3]**2).mean()); ii = np.sqrt((r[:, 2]**2).mean())
        print(f'{a}-{b[2:]} top {frac:.0%}: trades {r[:,0].mean():.0f}, sd per trade {100*r[:,1].mean():.1f}%, SE if independent {100*ii:.2f}%, SE by quarter {100*e:.2f}%, implied correlation {r[:,4].mean():.3f}, smallest edge found 80% of the time {100*Z*e:.2f}% (independent {100*Z*ii:.2f}%)')
