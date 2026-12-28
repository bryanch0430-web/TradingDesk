import sys, time; sys.path.insert(0, __file__.rsplit('\\',1)[0].rsplit('/',1)[0])
import remote as R
t=time.time(); f=R.month(sys.argv[1]); m=f.metadata
print(m.num_rows, m.num_row_groups, f.schema_arrow, round(time.time()-t,1))
sz={}
for i in range(m.num_row_groups):
    g=m.row_group(i)
    for c in range(g.num_columns): k=g.column(c); sz[k.path_in_schema]=sz.get(k.path_in_schema,0)+k.total_compressed_size
print(sz)
for i in list(range(3))+[m.num_row_groups-1]:
    g=m.row_group(i); s=[g.column(c).statistics for c in range(g.num_columns) if g.column(c).path_in_schema in('ticker','timestamp')]
    print(i,g.num_rows,[(x.min,x.max) for x in s if x])
print(R.COUNT)
