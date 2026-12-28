"""OpenSourceAP: schema plus a small sample of the EarningsSurprise column only. Never reads AnnouncementReturn or any price/return column."""
import numpy as np, pandas as pd
from hf_remote import open_pq
f = open_pq("OpenSourceAP/CrossSection", "Firm%20Level%20Characteristics/Predictors.parquet"); m = f.metadata
n = [x.name for x in f.schema_arrow]; print("rows", m.num_rows, "row groups", m.num_row_groups, "columns", len(n)); print([c for c in n if any(k in c.lower() for k in ("earn", "surp", "rev6", "permno", "yyyymm", "ticker", "cik"))])
i = n.index("EarningsSurprise"); print("EarningsSurprise compressed MB", sum(m.row_group(r).column(i).total_compressed_size for r in range(m.num_row_groups)) / 1e6)
yi = n.index("yyyymm"); s = [m.row_group(r).column(yi).statistics for r in range(m.num_row_groups)]; print("yyyymm range per group (first 3)", [(x.min, x.max) for x in s[:3] if x])
rg = np.linspace(0, m.num_row_groups - 1, min(8, m.num_row_groups)).astype(int); d = f.read_row_groups(sorted(set(rg.tolist())), columns=["permno", "yyyymm", "EarningsSurprise"]).to_pandas()
d = d[(d.yyyymm >= 200501) & (d.yyyymm <= 202012)]; print("sampled rows 2005-2020", len(d), "permnos", d.permno.nunique(), "non-null SUE", round(d.EarningsSurprise.notna().mean(), 3))
x = d.dropna(subset=["EarningsSurprise"]); last = x.groupby("permno").yyyymm.max(); print("sampled permnos with SUE", len(last), "whose SUE ends before 2020:", int((last < 202001).sum()))
