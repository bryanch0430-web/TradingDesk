"""Tests on synthetic data only."""

import numpy as np
import pandas as pd
import pytest

from links import dotted
from market import year
from opens import table
from q2 import nearest, panel, raw_files, unadjust
from restated import events


def test_nearest_finds_the_factor_and_signs_the_miss():
    f, miss = nearest(np.array([2.02, 0.1, 1.24, 0.98]))
    assert f[:3].tolist() == pytest.approx([2, 0.1, 1.25])
    assert miss[0] > 0 > miss[2]
    assert abs(miss[3]) > 0.15


def test_unadjust_multiplies_by_later_splits_only():
    d = pd.to_datetime(['2010-01-04', '2010-01-05', '2010-01-06'])
    b = pd.DataFrame(
        {'y': 'A', 'src': 'sp', 'd': d, 'volume': 1, 'open': 5.0, 'high': 5.0, 'low': 5.0, 'close': 5.0}
    )
    out = unadjust(b, pd.DataFrame({'d': [d[1], d[2]], 'factor': [2.0, 3.0]}))
    assert out.close.tolist() == [30.0, 15.0, 5.0]


def test_no_year_after_2020_can_be_read():
    with pytest.raises(AssertionError):
        panel([2021])
    with pytest.raises(AssertionError):
        raw_files([2021])


def test_dotted_spelling():
    assert dotted('CMCSA') == ['CMCSA', 'CMCS.A']
    assert dotted('GOOGL') == ['GOOGL'] and dotted('IBM') == ['IBM']


def test_table_leaves_missing_prices_out_of_the_rates():
    x = pd.DataFrame({'p': [10.0, 10.2, 11.0, np.nan], 'ref': 10.0, 'k': 1.0})
    t = table(x, 'p', 'ref', [pd.Series(['a'] * 4)])
    assert t.loc['a', 'null %'] == 25
    assert t.loc['a', '>1 %'] == pytest.approx(66.667)
    assert t.loc['a', '>5 %'] == pytest.approx(33.333)


def facts(shares_after: float, eps_after: float) -> pd.DataFrame:
    rows = [
        (1, 'shd', 'q1', 'q1e', 100.0, '2012-05-01'),
        (1, 'epsd', 'q1', 'q1e', 2.0, '2012-05-01'),
        (1, 'shd', 'q1', 'q1e', shares_after, '2013-05-01'),
        (1, 'epsd', 'q1', 'q1e', eps_after, '2013-05-01'),
    ]
    return pd.DataFrame(rows, columns=['cik', 'tag', 'start', 'end', 'val', 'filed'])


def test_restatement_event_needs_shares_and_earnings_to_agree():
    e = events(facts(200.0, 1.0))
    assert len(e) == 1 and e.factor.iloc[0] == pytest.approx(2)
    assert len(events(facts(200.0, 2.0))) == 0
    assert len(events(facts(100.0, 1.0))) == 0


def test_year_compounds():
    r = pd.Series([0.1, 0.1], index=pd.to_datetime(['2010-01-04', '2010-01-05']))
    assert year(r).loc[2010] == pytest.approx(21.0)
