"""One number per file of panel2 that does not depend on the order of rows, to compare two builds."""

from common import NEW, connect

c = connect()
for f in sorted(NEW.glob('*.parquet')):
    r = c.execute(f"select count(*), sum(hash(columns(*)::varchar)::hugeint % 1000000007) from '{f.as_posix()}'").fetchone()
    print(f.name, r[0], hash(tuple(int(x or 0) for x in r[1:])) % 10**12)
