"""Two files of the rebuild have another checksum: is the content the same?"""
import t2

c = t2.con()
for f in ('changes', 'excluded'):
    a, b = (f"read_parquet('{(x / (f + '.parquet')).as_posix()}')" for x in (t2.NEW, t2.OUT / 'rebuild/panel2'))
    print(f, c.execute(f"select (select count(*) from {a}), (select count(*) from {b}), (select count(*) from (select * from {a} except all select * from {b})), "
                       f"(select count(*) from (select * from {b} except all select * from {a}))").fetchall())
