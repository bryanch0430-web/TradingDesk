"""desk: leveraged-ETF watch desk. Paper log only; never places an order.

Isolation: imports neither `s3` nor `patterns_core`; reads and writes only data/desk and logs/desk.
"""
