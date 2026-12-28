"""Whole trading days from the DoltHub-derived CSV on Hugging Face (sorted by date), against the HF minute set and the Nasdaq directory.
Reads a byte window, keeps complete days before 2021 only."""
import pathlib, sys, requests
import pandas as pd
D = pathlib.Path(sys.argv[1]); U = 'https://huggingface.co/datasets/siddharthmb/stocks-ohlcv/resolve/main/ohlcv.csv'
FAM = 'EMC DELL HNZ YHOO SIAL GENZ BHI TWX CELG AGN APC STI BBT MON HOT PCLN'.split()
for off in (0, 60_000_000, 100_000_000, 200_000_000, 300_000_000, 400_000_000, 500_000_000):
    r = requests.get(U, headers={'Range': f'bytes={off}-{off+900_000}'}, timeout=60); rows = r.text.split('\n')[1:-1]
    d = pd.DataFrame([x.split(',') for x in rows], columns=['date', 'sym', 'o', 'h', 'l', 'c', 'v']); d = d[d.date < '2021-01-01']
    days = sorted(d.date.unique()); day = days[0] if off == 0 else days[1] if len(days) > 2 else None
    if day is None: print(off, days); continue
    s = set(d[d.date == day].sym); print(off, day, 'symbols', len(s), 'present:', [x for x in FAM if x in s])
