"""Hand-made cases for the 5%-of-total-equity band (engine.py line 57)."""
from common import *
T = 8; O = np.full((T, 20), 100.); C = O.copy(); D = np.zeros((T, 20)); W = np.full((T, 20), np.nan)
W[0] = .05; W[3] = .01
a = esim(panel(O, C, D), W, 25600); print('1. 20 names at 5%; the rule cuts every target to 1%. Exposure before', round(a['exp'][3], 3), 'after', round(a['exp'][5], 3), '(should be 0.200). Any cut or top-up smaller than 5% of equity is ignored.')
W[:] = np.nan; W[0] = .05; O[3:, :10] = C[3:, :10] = 180.; O[3:, 10:] = C[3:, 10:] = 40.; W[4, :10] = .05; W[4, 10:] = 0
T2 = 8; O2 = np.hstack([O, np.full((T, 10), 100.)]); W2 = np.hstack([W, np.full((T, 10), np.nan)]); W2[0, 20:] = 0; W2[4, 20:] = .05
a = esim(panel(O2, O2.copy(), np.zeros(O2.shape)), W2, 25600); print('2. 20 names at 5%. Ten rise 80%, ten fall 60% and are replaced by ten new names. Exposure after the switch', round(a['exp'][5], 3), ' cash', round(1 - a['exp'][5], 3), 'of equity, interest charged 0')
print('3. Upper limit for k equal slots: 1 + (k-1) x 5%:', {k: round(1 + (k - 1) * .05, 2) for k in (3, 5, 10, 20, 50)})
