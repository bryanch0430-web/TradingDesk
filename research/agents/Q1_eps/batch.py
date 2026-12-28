"""Print the key view of sample filings a to b."""

import pathlib
import sys

import pandas as pd
from look import key_view, lines_of

d = pd.read_csv(pathlib.Path(__file__).with_name("sample120.csv"), dtype=str)
for k in range(int(sys.argv[1]), int(sys.argv[2])):
    r = d.iloc[k]
    print(f"\n=== {k} {r.ticker} {r.accession} filed {r.filingDate}")
    print("\n".join(key_view(lines_of(r.accession), int(sys.argv[3]) if len(sys.argv) > 3 else 34)))
