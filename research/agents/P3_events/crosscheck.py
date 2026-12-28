"""Rebuild the event table without P2's chain and compare the symbols. usage: python crosscheck.py"""

import chain
import events
import pandas as pd
from paths import OUT


def main() -> None:
    a = pd.read_parquet(OUT / 'events.parquet').set_index('event_id')
    fb = chain.join_spellings(chain.fallback())
    chain.load_stretches = lambda: fb
    events.freeze = lambda without_p2: 'fallback'
    b = events.output(events.build()[0]).set_index('event_id')
    j = a[['year', 'stock_set', 'symbol', 'keep', 'drop_reason']].join(
        b[['symbol', 'keep']].add_suffix('_fb')
    )
    m = j[j.stock_set.eq('main')]
    both = m[m.symbol.notna() & m.symbol_fb.notna()]
    print(
        'kept main with P2',
        int(m.keep.sum()),
        'without',
        int(m.keep_fb.sum()),
        'in both',
        int((m.keep & m.keep_fb).sum()),
    )
    print('symbol differs where both have one', int((both.symbol != both.symbol_fb).sum()), 'of', len(both))
    diff = both[(both.symbol != both.symbol_fb) & both.keep]
    print('of the kept', len(diff), 'by year', diff.groupby('year').size().to_dict())
    diff.reset_index().to_csv(OUT / 'crosscheck_diff.csv', index=False)
    print(diff.sample(min(25, len(diff)), random_state=1)[['symbol', 'symbol_fb']].to_string())


if __name__ == '__main__':
    main()
