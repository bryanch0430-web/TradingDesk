"""List the drawing streams (form XObjects) of a PDF. usage: pdfstreams.py file.pdf outdir"""
import re,sys,zlib,pathlib
b=open(sys.argv[1],'rb').read();out=pathlib.Path(sys.argv[2]);out.mkdir(exist_ok=True)
n=0
for m in re.finditer(rb'(\d+) 0 obj\s*(<<.*?>>)\s*stream\r?\n',b,re.S):
    d=m.group(2)
    if len(d)>3000:continue
    L=re.search(rb'/Length (\d+)(?! \d+ R)',d)
    end=m.end()+int(L.group(1)) if L else b.find(b'endstream',m.end())
    s=b[m.end():end]
    if b'FlateDecode' in d:
        try:s=zlib.decompressobj().decompress(s)
        except Exception:continue
    if b'/Form' in d:
        (out/f'{int(m.group(1))}.txt').write_bytes(s);print(m.group(1).decode(),len(s),re.search(rb'/BBox ?\[[^\]]*\]',d).group(0).decode(),(re.search(rb'/PTEX.FileName ?\([^)]*\)',d) or [b''])[0].decode('latin1'))
