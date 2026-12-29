"""Agent F: independent second implementation of the PEAD preregistration (RESEARCH_PLAN.md with section 12a,
readings 1 to 27, and research/datasets/FROZEN_FORMAT.md).

Written from these pages alone. Only made-up data has been used; the lead starts the run on real data.

  sessions, bars, market   calendar, price store (one sorted key, binary search), series ends, interest
  adapter                  the only module that knows the frozen folder; unknown words and 2021+ stop the run
  events                   acceptance time -> b, R, EAR, eligibility, threshold, signal
  costs                    fees of both plans, half-spread from the frozen table
  trades                   fills, slots, long ledger (one row per trade and day)
  bench, stats, study      SPY and basket, Newey-West and the rest, one whole period with all tests
  run, fake, ../compare    command line, made-up input, comparison of two results

REPORT.md lists how the sentences were read that still allow two readings.
"""
import os

for _name in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS'):    # others share the machine
    os.environ.setdefault(_name, '4')
