import json,csv,engine as e
K='yrs cagr gcagr sharpe pf dd alpha t ew ewt turn ntr tr'.split();rows=[];f=lambda v:round(v,3) if isinstance(v,(int,float)) and v==v else ''
for i in(1,2,3):
    for k,nm,p,plan,m,dl,g,z in json.load(open(e.ROOT/f'research/results/round{i}.json')):rows.append([k,nm,i,str(p),'',plan,m,dl,g]+[f(z.get(x,'')) for x in K])
for k,nm,p,n,kw,g,z in json.load(open(e.ROOT/'research/results/round4.json')):rows.append([k,nm,4,str(p),n,'fixed',kw.get('mult',1),kw.get('delay',0),g]+[f(z.get(x,'')) for x in K])
for lab,z in json.load(open(e.ROOT/'research/results/holdout_F01_F02.json')).items():rows.append([lab.split()[0],lab,2,'main','','see label','','','HOLD']+[f(z.get(x,'')) if x!='tr' else '' for x in K])  # per-trade figure omitted: computed before the fix of 2026-12-28
for g,sg,k,h,n,raw,ex,t in json.load(open(e.ROOT/'research/results/e01.json')):rows.append(['E01',k,1,f'{g} h={h}','','gross',0,0,sg,'','',round(raw,3),'','','',round(ex,3),round(t,2),'','','',n,''])
w=csv.writer(open(e.ROOT/'research/experiment_registry.csv','w',newline=''));w.writerow('id,name,round,params,positions,fee_plan,cost_mult,delay_days,segment,years,net_cagr_pct,gross_cagr_pct,sharpe_excess,monthly_pf,max_dd_pct,alpha_spy_or_excess_pct,t,alpha_equal_weight_pct,t_equal_weight,turnover_per_year,trades,avg_trade_net_pct'.split(','));w.writerows(rows);assert all(len(r)==22 for r in rows);print(len(rows))
