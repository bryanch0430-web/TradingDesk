"""Plants one bug at a time against readings 32, 34, 35 and the format page, and says which test notices it.

  python checks/planted_bugs.py SCRATCH_FOLDER

Works on a copy in a new folder inside SCRATCH_FOLDER and deletes only that; the program itself is not
touched. Made-up data only.
"""

import pathlib
import shutil
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parents[1]
TESTS = ('test_readings.py', 'test_series.py', 'test_trades.py', 'test_guards.py')
SETTLE = 'np.full(len(f.e), s.at_close)'
SILENT = '    if len(silent):\n        loud.append('
BUGS = {
    '32: closed at the period end pays the auction': (
        'trades.py',
        "bps_out = m.spread.half_spread(s.spread, year[f.x], dv, f.p_out, auction)",
        "bps_out = m.spread.half_spread(s.spread, year[f.x], dv, f.p_out, auction | (f.kind == PERIOD_END))",
    ),
    '32: a delisting in N4 pays the open': (
        'trades.py',
        "bps_out = m.spread.half_spread(s.spread, year[f.x], dv, f.p_out, auction)",
        "bps_out = m.spread.half_spread(s.spread, year[f.x], dv, f.p_out, auction & (f.kind != DELISTED))",
    ),
    '32: exchange fee of the Tiered plan by the hour': (
        'trades.py',
        'fees(n1, f.p_out, True, s.plan, auction)',
        'fees(n1, f.p_out, True, s.plan, auction | (f.kind == PERIOD_END))',
    ),
    '32: N4 pays the open': ('trades.py', SETTLE, 'np.zeros(len(f.e), bool)'),
    '34: a stop without a row is an end with a loss': (
        'adapter.py',
        SILENT,
        '    last[quiet], haircut[quiet] = final[quiet], loss(info.exchange.fillna(""))[quiet]\n' + SILENT,
    ),
    '34: a stop without a row is an end without a loss': (
        'adapter.py',
        SILENT,
        '    last[quiet] = final[quiet]\n' + SILENT,
    ),
    '34: every price file is hashed': (
        'run.py',
        'for f in [*bars, *',
        "for f in [*sorted(folder.glob('bars_*.parquet')), *",
    ),
    '34: a later price file is opened': (
        'adapter.py',
        '    spy_sid = check_symbols(files)\n',
        "    spy_sid = check_symbols(sorted(folder.glob('bars_*.parquet')))\n",
    ),
    '34: SPY or a listed stock counted as stopped': (
        'adapter.py',
        '(final < end) & (np.arange(len(sids)) != spy)',
        '(final <= end)',
    ),
    '35: exit price after the loss': ('trades.py', "'exit_price': f.p_last", "'exit_price': f.p_out"),
    '35: the loss is written but not booked': ('trades.py', 'p_last * (1 - loss), adj_in', 'p_last, adj_in'),
    '35: costs of a delisting on the price before the loss': (
        'trades.py',
        "fees(n1, f.p_out, True",
        "fees(n1, f.p_last, True",
    ),
    '35: loss also without a delisting': (
        'trades.py',
        'loss = np.where(kind == DELISTED, m.haircut[sid], 0.0)',
        'loss = np.where(kind != SOLD, m.haircut[sid], 0.0)',
    ),
    'format: is_common not checked without an exchange': (
        'adapter.py',
        "!= (category == 'common')\n    if clash",
        "!= (category == 'common')\n    clash &= exchange != ''\n    if clash",
    ),
    'format: 30% for an empty exchange': (
        'adapter.py',
        "exchange.isin(['NYSE', 'AMEX'])",
        "exchange.isin(['NYSE', 'AMEX', ''])",
    ),
    'format: event without an exchange': ('adapter.py', " & (exchange != '') & (drop", ' & (drop'),
    'format: adj taken as shares per share bought': (
        'trades.py',
        'b.adj[end] / adj_in',
        'b.adj[end]',
    ),
    'format: one space in checksums.txt': ('run.py', '{64})  (', '{64}) +('),
    'compare: the loss does not decide': (
        '../compare.py',
        "'exit_price', 'delist_loss')\nCOLUMNS",
        "'exit_price')\nCOLUMNS",
    ),
}


def main(parent: pathlib.Path) -> None:
    scratch = pathlib.Path(tempfile.mkdtemp(prefix='planted_', dir=parent))
    copy, missed = scratch / 'copy', 0
    for name, (file, old, new) in BUGS.items():
        shutil.rmtree(copy, ignore_errors=True)
        shutil.copytree(HERE, copy, ignore=shutil.ignore_patterns('__pycache__', '.ruff_cache'))
        target = copy / 'replica' / file
        text = target.read_text(encoding='utf-8')
        if text.count(old) != 1:
            raise SystemExit(f'{name}: the place was found {text.count(old)} times')
        target.write_text(text.replace(old, new), encoding='utf-8')
        # the test of the format page looks for the page beside the real folder, not beside the copy
        run = subprocess.run(
            [
                sys.executable,
                '-m',
                'pytest',
                '-x',
                '-W',
                'ignore',
                '--basetemp',
                str(scratch / 'tmp'),
                '--deselect',
                'tests/test_guards.py::test_the_format_page_and_the_adapter_agree',
                *(f'tests/{t}' for t in TESTS),
            ],
            cwd=copy,
            capture_output=True,
            text=True,
            encoding='utf-8',
            check=False,
        )
        hit = [x.split()[1] for x in run.stdout.splitlines() if x.startswith(('FAILED', 'ERROR '))]
        missed += not hit
        print(f'{"caught" if hit else "MISSED"}  {name}  <- {hit[0] if hit else "-"}', flush=True)
    shutil.rmtree(scratch, ignore_errors=True)
    print(f'{len(BUGS)} bugs, {missed} missed')


if __name__ == '__main__':
    main(pathlib.Path(sys.argv[1]).resolve())
