"""Filing extraction: item codes, the 2020-12-31 cut, and both archive layouts."""
import json
import pathlib
import sys
import zipfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / 'datasets'))
import pandas as pd  # noqa: E402
import sec_filings as f  # noqa: E402


def block(r):
    keys = f.COLS
    return {k: [x.get(k, '') for x in r] for k in keys}


def test_extract(tmp_path):
    a = [dict(accessionNumber='1', form='8-K', items='2.02,9.01', filingDate='2020-12-31'),
         dict(accessionNumber='2', form='8-K', items='2.02', filingDate='2021-01-01'),
         dict(accessionNumber='3', form='8-K', items='5.02', filingDate='2019-01-01'),
         dict(accessionNumber='4', form='10-Q', items='', filingDate='2010-05-01')]
    b = [dict(accessionNumber='5', form='8-K', items='7,12', filingDate='2004-04-20'),
         dict(accessionNumber='6', form='8-K', items='12.5', filingDate='2004-04-20')]
    z = tmp_path / 's.zip'
    with zipfile.ZipFile(z, 'w') as h:
        h.writestr('CIK0000000007.json', json.dumps(dict(name='X', tickers=['X'], exchanges=['NYSE'],
                                                         filings=dict(recent=block(a)))))
        h.writestr('CIK0000000007-submissions-001.json', json.dumps(block(b)))
    f.main(str(z), tmp_path, 1)
    got = pd.read_parquet(tmp_path / 'filings.parquet')
    assert sorted(got.accessionNumber) == ['1', '4', '5'] and set(got.cik) == {7}
