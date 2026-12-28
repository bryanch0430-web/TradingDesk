"""html -> text, table cells joined by ' | '. usage: h2t.py in.html > out"""
import sys,re,html
from html.parser import HTMLParser
class P(HTMLParser):
    def __init__(s):super().__init__();s.o=[];s.k=0
    def handle_starttag(s,t,a):
        if t in('script','style','noscript'):s.k+=1
        if t in('tr','p','div','li','h1','h2','h3','h4','br','section'):s.o.append('\n')
        if t in('td','th'):s.o.append(' | ')
    def handle_endtag(s,t):
        if t in('script','style','noscript'):s.k=max(0,s.k-1)
    def handle_data(s,d):
        if not s.k:s.o.append(d)
p=P();p.feed(open(sys.argv[1],encoding='utf-8',errors='replace').read())
t=''.join(p.o);t=re.sub(r'[ \t\r]+',' ',t);t=re.sub(r'\n\s*\n+','\n',t)
sys.stdout.reconfigure(encoding='utf-8');print(t)
