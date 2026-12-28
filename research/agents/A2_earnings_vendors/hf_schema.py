import sys; from hf_remote import open_pq
for a in sys.argv[1:]:
    ds, p = a.split("::"); f = open_pq(ds, p); print("##", a, "rows", f.metadata.num_rows, "row groups", f.metadata.num_row_groups)
    print("  ", [(x.name, str(x.type)) for x in f.schema_arrow])
