import math
print('部位 USD | 每次來回成本% (Fixed / Tiered),大型 ETF 2 bps、槓桿基金 6 bps 每邊')
for v in(320,640,1280,2560,5120,12800):
    f=lambda c,h:100*2*(min(c,.01*v)/v+h/1e4);print(f"{v:6d} (HK${v*7.84:,.0f}) | ETF {f(1,2):.2f} / {f(.45,2):.2f} | 槓桿 {f(1,6):.2f} / {f(.45,6):.2f}")
for n,(k,m,t) in {'V1':(79,.33,1.39),'V2':(78,.27,1.13)}.items():
    se=m/t;sd=se*k**.5
    for pl,c in(('Fixed',.276),('Tiered',.190)):
        x=m-c;print(f"{n} {pl}: 毛超額 {m}% 標準差 {sd:.1f}% 扣來回 {c}% 後 {x:+.2f}% (t {x/se:+.2f});若這是真值,80% 功效需 {((1.645+.84)*sd/x)**2:,.0f} 筆獨立交易")
