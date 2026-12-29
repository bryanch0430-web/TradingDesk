"""One command: data/research/panel -> data/research/panel2.   python research/agents/R2_panel/build.py [first step]

Every step is a program of this folder and stops the build if it fails. Work files go to data/research/agents/R2_panel.
"""

import shutil
import subprocess
import sys
import time

from common import HERE, NEW, OUT, PARTS, STAGE, YEARS

STEPS = {
    'secnames': [['secnames.py']],  # filer names, former names, successor papers
    'base': [['base.py']],  # raw and old values of every row side by side
    'series': [['series.py']],  # cuts, links, removed lines
    'events': [['events.py']],  # splits and value days
    'prices': [['prices.py', 'noise']] + [['prices.py', str(k)] for k in range(PARTS)],  # opens and closes
    'finish': [['finish.py', 'factors']]
    + [['finish.py', 'part', str(k)] for k in range(PARTS)]
    + [['finish.py', 'year', str(y)] for y in YEARS]
    + [['finish.py', 'tables']],
    'ciks': [['ciks.py']],  # company number of every line by period
    'sweep': [['sweep.py']],  # last sweep; prints moves without a verdict
}


def main() -> None:
    names = list(STEPS)
    first = names.index(sys.argv[1]) if len(sys.argv) > 1 else 0
    STAGE.mkdir(parents=True, exist_ok=True)
    for name in names[first:]:
        t = time.time()
        for cmd in STEPS[name]:
            r = subprocess.run([sys.executable, *cmd], cwd=HERE, capture_output=True, text=True, encoding='utf-8')
            print(' '.join(cmd), '|', r.stdout.strip()[-1500:], flush=True)
            if r.returncode:
                sys.exit(f'{cmd} failed\n{r.stderr[-3000:]}')
        print(f'== {name}: {time.time() - t:.0f} s', flush=True)
    NEW.mkdir(exist_ok=True)
    files = [f for f in sorted(STAGE.iterdir()) if not f.name.startswith(('part_', 'changes_'))]
    for f in files:
        shutil.copy2(f, NEW / f.name)
    print(len(files), 'files in', NEW, '| work files in', OUT)


if __name__ == '__main__':
    main()
