"""Writes bars_YYYY, events, securities, delist and companies of data/research/frozen with one command.

usage: python build.py            stops when an input is not the recorded one (inputs.json)
       python build.py --accept   records the inputs as they are now, then builds
       python build.py --accept --panel panel2    the same from another price folder; it stays recorded
       --loose                    prints lines of the hand lists that match nothing instead of stopping

Everything is made in the scratch folder, checked by summary.py, and only then moved to frozen/. Files of the lead
in that folder (eps, spread, factors, irx, spy) are not touched; in checksums.txt only our own lines are replaced.
"""

import json
import os
import shutil
import subprocess
import sys
import time

import numpy as np
import pandas as pd

import delist
import events
import mapping
import securities
import summary
from config import FROZEN, HERE, INPUTS, LOCK, OUT, YEARS, check_inputs, input_sums, sha
from words import Companies

STAGE = OUT / 'stage'
SCAN = OUT / 'scan_inputs.json'
OPEN_END = np.datetime64('2020-12-14')  # from here on only an end with a filing behind it gets a row
TABLES = ('events', 'securities', 'delist', 'companies')


def scan(sums: dict[str, str]) -> None:
    """The slow pass over the SEC archive (1 minute); kept as long as the archive and the master do not change."""
    key = {k: sums[k] for k in ('submissions', 'master', 'companies')} | {'code': sha(HERE / 'scan_sec.py')}
    files = [OUT / 'sec_company.parquet', OUT / 'sec_items.parquet']
    if SCAN.exists() and all(f.exists() for f in files) and json.loads(SCAN.read_text()) == key:
        return
    run = [sys.executable, str(HERE / 'scan_sec.py')]
    parts = [subprocess.Popen([*run, str(i)]) for i in range(3)]
    if any(p.wait() for p in parts):
        raise SystemExit('the SEC scan failed')
    subprocess.run([*run, 'join'], check=True)
    SCAN.write_text(json.dumps(key, indent=1))


def tables() -> dict[str, pd.DataFrame]:
    """The four tables, and side tables with everything behind them."""
    facts = Companies(pd.read_parquet(OUT / 'sec_company.parquet'))
    chain = securities.with_words(mapping.load_chain())
    d = events.population()
    d['k'] = events.last_close_before(d)
    d = events.only_listed(events.attach(d, chain, facts), chain)
    d = events.one_per_accession(d).reset_index(drop=True)
    d = events.prove(events.add_words(d, chain, facts), chain)
    ev, side = events.finish(d)

    sec = securities.table(chain, side, facts)
    numbers = pd.read_parquet(INPUTS['chain_final'], columns=['sid', 'sid0']).drop_duplicates('sid')
    chain['sid0'] = chain.sid.map(numbers.set_index('sid').sid0).fillna(chain.sid).astype('int64')
    ends = delist.build(chain, sec)
    with_event = set(side.sid[side.category.eq('common')].dropna().astype(int))
    ends['wanted'] = ends.category.eq('common') | ends.sid.isin(with_event)
    known = ~ends.found.isin(['nothing', 'no_company_number']) | ends.how.ne('') | ends.by_hand
    late = ends.last_day.ge(OPEN_END)
    split = ends.symbol.eq('GOOGL') & late  # reading 27: missing data, no end
    ends['row'] = ends.wanted & (~late | known) & ~split
    gone = ends[ends.row]

    sic = pd.read_parquet(OUT / 'sec_company.parquet', columns=['cik', 'sic']).drop_duplicates('cik')
    sic['sic'] = pd.to_numeric(sic.sic, errors='coerce').astype('Int32')
    ciks = pd.DataFrame({'cik': sorted(set(ev.cik) | set(sec.cik.dropna().astype(int)))})
    return {
        'events': ev.astype({'cik': 'int64'}),
        'securities': sec[['sid', 'cik', 'symbol', 'category', 'exchange', 'is_common']].astype(
            {'sid': 'int32', 'cik': 'Int64'}
        ),
        'delist': gone[['sid', 'last_day', 'reason', 'exchange']].astype({'sid': 'int32'}).sort_values('sid'),
        'companies': ciks.merge(sic, on='cik', how='left'),
        'side_events': side,
        'side_securities': sec,
        'side_delist': ends,
        'side_chain': chain,
    }


def write(out: dict[str, pd.DataFrame]) -> None:
    STAGE.mkdir(parents=True, exist_ok=True)
    for name, d in out.items():
        folder = OUT if name.startswith('side_') else STAGE
        d.to_parquet(folder / f'{name}.parquet', index=False)
    names = pd.read_parquet(OUT / 'sec_company.parquet', columns=['cik', 'name']).set_index('cik').name
    e, x = out['side_events'], out['side_delist']
    e = e.assign(filer=e.cik.map(names))
    gone = e[e.refused.ne('')]
    keys = ['cik', 'filer', 'refused_symbol', 'refused', 'chain_symbol']
    lists = {
        'refused': gone.groupby(keys, dropna=False).filing_date.agg(['size', 'min', 'max']).reset_index(),
        'ends_unknown': x[x.row & x.reason.eq('unknown')],
        'ends_without_row': x[x.wanted & ~x.row],
    }
    for name, d in lists.items():
        d.to_csv(OUT / f'{name}.csv', index=False, lineterminator='\n')


def publish(sums: dict[str, str]) -> None:
    """Copies the bars (never links: the panel may be rewritten in place), moves the tables, updates checksums.txt."""
    FROZEN.mkdir(parents=True, exist_ok=True)
    done = {}
    for y in YEARS:
        name, want = f'bars_{y}.parquet', sums[f'bars_{y}']
        target = FROZEN / name
        if not target.exists() or sha(target) != want:
            part = FROZEN / f'{name}.part'
            shutil.copyfile(INPUTS[f'bars_{y}'], part)
            if sha(part) != want:
                raise SystemExit(f'{name} changed while it was copied')
            os.replace(part, target)
        done[name] = want
    for name in TABLES:
        part = FROZEN / f'{name}.parquet.part'
        shutil.copyfile(STAGE / f'{name}.parquet', part)
        os.replace(part, FROZEN / f'{name}.parquet')
        done[f'{name}.parquet'] = sha(FROZEN / f'{name}.parquet')
    book = FROZEN / 'checksums.txt'
    old = book.read_text(encoding='utf-8').splitlines() if book.exists() else []
    keep = [x for x in old if x.strip() and x.split()[-1].lstrip('*') not in done]
    lines = sorted([*keep, *(f'{v}  {k}' for k, v in done.items())], key=lambda x: x.split()[-1])
    book.write_text('\n'.join(lines) + '\n', encoding='utf-8', newline='\n')


def main() -> None:
    t = time.time()
    OUT.mkdir(parents=True, exist_ok=True)
    if '--accept' in sys.argv:
        LOCK.write_text(json.dumps(input_sums(), indent=1) + '\n', encoding='utf-8', newline='\n')
    sums = check_inputs()
    print(f'{len(sums)} inputs are the recorded ones ({time.time() - t:.0f} s)', flush=True)
    scan(sums)
    write(tables())
    print(f'tables made ({time.time() - t:.0f} s)', flush=True)
    summary.check(STAGE, bars={y: INPUTS[f'bars_{y}'] for y in YEARS})
    if input_sums() != sums:
        raise SystemExit('an input changed during the build; nothing was written to frozen/')
    publish(sums)
    print(f'frozen/ written ({time.time() - t:.0f} s)', flush=True)
    summary.report(FROZEN)
    print(f'done ({time.time() - t:.0f} s)')


if __name__ == '__main__':
    main()
