"""E14 (hold SPY overnight only) has a result in FAILED_EXPERIMENTS.md but no code and no registry row. Recompute its gross mean on SPY to 2020-12-31."""
import _env,numpy as np
e=_env.e;P=e.panel(['SPY','IWM'])
for g in('DISC','VAL'):
    for j,s in enumerate(P['syms']):
        x=P['on'][e.seg(g),j];x=x[~np.isnan(x)];print(g,s,'mean overnight return %.2f bps'%(1e4*x.mean()),'t %.1f'%(x.mean()/x.std()*len(x)**.5),'n',len(x))
