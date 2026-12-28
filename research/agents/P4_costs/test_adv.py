"""Test of adv.py on invented volumes."""

import duckdb
import numpy as np
import pandas as pd
from adv import trailing_adv


def test_window_excludes_the_day_and_uses_the_last_sixty():
    days = pd.bdate_range("2010-01-04", periods=100)
    rng = np.random.default_rng(1)
    frame = pd.concat(
        [pd.DataFrame({"ticker": t, "d": days, "dv": rng.uniform(1, 9, 100)}) for t in ("A", "B")]
    )
    con = duckdb.connect()
    con.register("bars", frame.sample(frac=1, random_state=2))
    got = trailing_adv(con, "bars", "2010-01-04", "2011-01-01").df().sort_values(["ticker", "d"])
    for name, part in got.groupby("ticker"):
        dv = frame[frame.ticker == name].dv.to_numpy()
        for i in (1, 30, 60, 99):
            row = part.iloc[i]
            assert row.adv60 == np.median(dv[max(0, i - 60) : i])
            assert row.n60 == min(i, 60)
            assert row.first_day == days[max(0, i - 60)]
        assert np.isnan(part.adv60.iloc[0])
