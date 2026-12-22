"""Validate the paired experiment, export summaries and manuscript tables."""
import json,sys,math,hashlib
import numpy as np
from pathlib import Path
from scipy.stats import t
from itertools import product
from collections import Counter
from run import all_jobs,VAR,HOME,read,save,sha
OUT=HOME/(sys.argv[1] if len(sys.argv)>1 else 'outputs')
TARGET=HOME/'draft/paper/sections'
LIVE=HOME.parent/'paper/sections'
def stats(xs):
    xs=np.array(xs,dtype=float)
    assert xs.shape==(20,)
    avg=float(xs.mean()); half=float(t.ppf(.975,19)*xs.std(ddof=1)/np.sqrt(20))
    return dict(mean=avg,lower=avg-half,upper=avg+half,positive=int((xs>0).sum()),n=20)
def fmt(z,k=2,sgn=True):
    return ('$'+(f'{z:+.{k}f}' if sgn else f'{z:.{k}f}')+'$')
def ci(s,k=2):
    return '$['+f'{s["lower"]:.{k}f}, {s["upper"]:.{k}f}'+']$'
def line(a):
    return ' & '.join(a)+r' \\'+'\n'
fields=('profit','satisfaction','served','revenue','cost_travel','cost_fixed','empty_km','reposition_km','loaded_km','n_reposition','total_orders')
modes=('synthetic','road','straight');scenes=('S1','S2','S3','S4')
available=(OUT/'daily.json').exists()
if available:
    data=read(OUT/'daily.json')
    for name,expected in data['meta']['inputs'].items():assert sha(HOME/name.replace(chr(92),'/'))==expected
    rows=data['rows']
else:
    rows=[row for f in sorted((OUT/'parts').glob('*_base.json')) for row in read(f)]
lookup={(r['metric'],r['scene'],r['seed'],r['variant'],r['policy']):r for r in rows}
wanted={(*job,p) for job in all_jobs() for p in VAR[job[3]]}
assert len(lookup)==len(rows)
if available:assert set(lookup)==wanted and len(lookup)==1600
assert all((*job,p) in lookup for job in all_jobs() if job[3]=='base' for p in 'ABCDE')
audit=Counter()
for key,r in lookup.items():
    m,s,i,v,p=key
    audit.update(r['audit'])
    assert r['pair_hash']==lookup[m,s,i,v,'E']['pair_hash']
    if m=='road':assert r['pair_hash']==lookup['straight',s,i,v,p]['pair_hash']
    if v not in ('lambda5','lambda10'):assert r['pair_hash']==lookup[m,s,i,'base',p]['pair_hash']
    assert abs(r['satisfaction']-r['served']/r['total_orders'])<1e-12
    assert r['cost_fixed']==1000 and r['reposition_km']<=r['empty_km']+1e-6
    calc=0.1064*(r['loaded_km']+r['empty_km']+(11*r['reposition_km'] if v=='cost12' else 0))
    assert abs(r['cost_travel']-calc)<1e-7 and abs(r['revenue']-calc-1000-r['profit'])<1e-7
    if p=='A':assert r['reposition_km']==0
comparison={}
def aggregate(metric,scene,variant):
    ss=scenes if scene=='avg' else [scene]
    series={}
    for p in VAR[variant]:
        series[p]={}
        for f in fields:
            values=np.array([np.mean([lookup[metric,s,i,variant,p][f] for s in ss]) for i in range(40,60)])
            series[p][f]=values*(100 if f=='satisfaction' else 1)
    for p in VAR[variant][:-1]:
        series['E-'+p]={f:series['E'][f]-series[p][f] for f in fields}
    if 'B' in series:series['B-A']={f:series['B'][f]-series['A'][f] for f in fields}
    return {k:{f:stats(a) for f,a in series[k].items()} for k in series}
base={m:{s:aggregate(m,s,'base') for s in (*scenes,'avg')} for m in modes}
vtest={v:aggregate('synthetic','S1',v) for v in VAR if v=='base' or available}
summary=dict(units='satisfaction in percent or percentage points. Paired differences: first policy minus second. avg: equal scene weights within each seed. 20 matched seeds, two-sided 95% Student t, 19 df.',
   rows=len(rows),optimal_solver_calls=audit['assign']+audit['reposition'],counts=dict(audit),checks_against_previous_road=comparison,base=base,sensitivity=vtest)
save(OUT/('summary.json' if available else 'interim.json'),summary)
print('Audit:',len(rows),audit,comparison)
for m in modes:
    for s,r in base[m].items():
        print(m,s,'means',' '.join(f'{r[p]["profit"]["mean"]:.2f}' for p in 'ABCDE'))
        for k in ('E-A','E-B','E-C','E-D'):
            if s=='avg' or k!='E-A':
                print(k,*(f'{r[k][f]["mean"]:.2f} [{r[k][f]["lower"]:.2f},{r[k][f]["upper"]:.2f}]' for f in ['profit','satisfaction']),
                   'served/extra rev/cost/km',*[round(r[k][f]['mean'],2) for f in ('served','revenue','cost_travel','reposition_km')])
for v,r in vtest.items():
    print('test',v,*(k+':'+str(round(r[k]['profit']['mean'],2))+' '+ci(r[k]['profit']) for k in r if k in ('E-A','E-C','E-B','E','C')))
if not available:sys.exit()
from module_tests import summarize as module_statistics
if (OUT/'modules.jsonl').exists():save(OUT/'modules_summary.json',module_statistics(OUT))
tables={}
table=''
for m,name in [('synthetic','合成'),('road','苏州道路')]:
    for s in scenes:
        r=base[m][s]
        table+=line([name if s=='S1' else '',s]+[fmt(r[p]['profit']['mean'],1,False) for p in 'ABCDE']+
           [fmt(r['E-C']['profit']['mean']),ci(r['E-C']['profit']),fmt(r['E']['satisfaction']['mean'],1,False)])
    if m=='synthetic':table+=r'\midrule'+'\n'
tables['main_rows']=table
table=''
for m,name in [('synthetic','合成'),('road','苏州道路')]:
    for j,k in enumerate(['E-A','E-B','E-C','E-D']):
        r=base[m]['avg'][k]
        table+=line([name if j==0 else '',('Baseline' if k=='E-D' else k[-1]),fmt(r['profit']['mean']),ci(r['profit']),
           fmt(r['satisfaction']['mean']),ci(r['satisfaction']),fmt(r['served']['mean']),fmt(r['reposition_km']['mean'])])
    if m=='synthetic':table+=r'\midrule'+'\n'
tables['effect_rows']=table
table=''
for s in scenes:
    r=base['road'][s]['E-D']
    table+=line([s,fmt(r['profit']['mean']),ci(r['profit']),fmt(r['satisfaction']['mean']),ci(r['satisfaction']),
                fmt(r['reposition_km']['mean']),fmt(base['straight'][s]['E-D']['profit']['mean']),ci(base['straight'][s]['E-D']['profit'])])
tables['time_rows']=table
table=''
for k,name in [('base','基准'),('P10','取货时限 10 分钟'),('P30','取货时限 30 分钟'),('cost12','调配费率 12 倍'),
               ('lambda5',r'$\lambda=5$ 公里'),('lambda10',r'$\lambda=10$ 公里'),('uniform','订单占比估计为 $1{:}1{:}1$'),('reverse','订单占比估计为 $1{:}2{:}3$')]:
    r=vtest[k]
    table+=line([name,fmt(r['C']['profit']['mean'],1,False),fmt(r['E']['profit']['mean'],1,False),
                 fmt(r['E-C']['profit']['mean'],1),ci(r['E-C']['profit'],1)])
tables['sensitivity_rows']=table
if (OUT/'modules_summary.json').exists():
    module=read(OUT/'modules_summary.json')
    comp=[('两模块的总体效果','EDM-PC 相对 Baseline','E-D'),('仅引入主动回充（PC）','Baseline + PC 相对 Baseline','M1-D'),('仅引入预计需求匹配（EDM）','Baseline + EDM 相对 Baseline','M2-D'),
        ('主动回充下的选仓收益','EDM-PC 相对 Baseline + PC','E-M1'),('预计需求匹配（无主动回充）','Baseline + EDM 相对 V','M2-V'),
        ('预计需求匹配（有主动回充）','EDM-PC 相对 V + PC','E-VR'),('两模块的交互作用','上述两行，后者减前者','(E-VR)-(M2-V)'),
        ('分组承接量上限','EDM-PC 相对 PR','E-PR'),('固定回充电量阈值','EDM-PC 相对 F20','E-F20'),('','EDM-PC 相对 F25','E-F25'),('','EDM-PC 相对 F30','E-F30')]
    def mci(v):return '$[%.2f, %.2f]$'%(v['lo'],v['hi'])
    rows_new=''
    for i,(name,control,key) in enumerate(comp):
        if i in (4,7):rows_new+=r'\midrule'+'\n'
        cells=[name,control]
        for batch in ('main','confirm'):
            v=module[batch]['contrasts'][key]['profit']
            cells.extend([fmt(v['mean']),mci(v)])
        rows_new+=line(cells)
    tables['module_rows']=rows_new
    rows_new=''
    for k,name in [('base','基准'),('battery80',r'电池容量 80\%'),('battery120',r'电池容量 120\%'),('orders60','期望日订单量 60 单'),('orders100','期望日订单量 100 单'),('fleet8','车队规模 8 辆'),('fleet12','车队规模 12 辆')]:
        result=module['sensitivity'][k]
        v=result['contrasts']['E-D']['profit']
        rows_new+=line([name]+[fmt(result['models'][model]['profit'],2,False) for model in 'DE']+[fmt(v['mean']),mci(v)])
    tables['robust_rows']=rows_new
for k,tbl in tables.items():
    (TARGET/(k+'.tex')).write_text('% Generated by summarize.py from matched daily records.\n'+tbl,encoding='utf8')

    if (HOME.parent/'code/paper_pipeline.py').is_file() and LIVE.is_dir():
        (LIVE/(k+'.tex')).write_bytes((TARGET/(k+'.tex')).read_bytes())
