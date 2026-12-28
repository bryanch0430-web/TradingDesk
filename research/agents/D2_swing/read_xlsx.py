"""Prints the cells of sheets 1 to 3 of the published Excel file (standard library only). Usage: python -I read_xlsx.py <file> [max rows a sheet]"""
import sys, zipfile, xml.etree.ElementTree as ET
z, N = zipfile.ZipFile(sys.argv[1]), "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
ss = ["".join(t.text or "" for t in si.iter(N + "t")) for si in ET.fromstring(z.read("xl/sharedStrings.xml"))] if "xl/sharedStrings.xml" in z.namelist() else []
for f in ("xl/worksheets/sheet1.xml", "xl/worksheets/sheet2.xml", "xl/worksheets/sheet3.xml"):
    rows = []
    for r in ET.fromstring(z.read(f)).iter(N + "row"):
        o = []
        for c in r.findall(N + "c"):
            v, fo, i = c.find(N + "v"), c.find(N + "f"), c.find(N + "is")
            o.append(("=" + (fo.text or "") + "|" if fo is not None else "") + (ss[int(v.text)] if v is not None and c.get("t") == "s" else (v.text or "") if v is not None else "".join(t.text or "" for t in i.iter(N + "t")) if i is not None else ""))
        rows.append(o)
    print("##", f, len(rows))
    for o in rows[: int(sys.argv[2]) if len(sys.argv) > 2 else 8]:
        print("  ", [x[:80] for x in o][:26])
