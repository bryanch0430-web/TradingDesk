"""One-sided p-values and 5% limits of the two gate t-values with (days - 1) degrees of freedom. Needs scipy."""
from scipy import stats

for name, t, days in (("V1", 1.3883, 20), ("V2", 1.1282, 19)):
    print(name, "t", t, "days", days, "one-sided p %.4f" % stats.t.sf(t, days - 1), "5%% limit %.3f" % stats.t.ppf(0.95, days - 1))
