"""Independent audit without running a solver. Run with Python 3 and PyMuPDF."""
import json, re, hashlib, math, statistics, sys
from pathlib import Path
from collections import Counter
from itertools import product
import fitz
assert __debug__, 'Run without -O'
home=Path(__file__).resolve().parent
out=home/'outputs'
paper=home/'draft/paper'
figs=home/'draft/figures'
def read(p):return p.read_text(encoding='utf8')
def load(f):return json.loads(read(out/f))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def check(x,note):
    if not x:raise ValueError(note)
daily=load('daily.json');s=load('summary.json');meta=load('meta.json')
check(daily['meta']==meta,'Metadata')
for name,b in meta['inputs'].items():check(sha(home/name.replace(chr(92),'/'))==b,name)
V={'base':'ABCDE','P10':'ABCE','P30':'ABCE','cost12':'ABCE','lambda5':'CE','lambda10':'CE','uniform':'CE','reverse':'CE'}
M=('synthetic','road','straight'); S=('S1','S2','S3','S4')
r={(a['metric'],a['scene'],a['seed'],a['variant'],a['policy']):a for a in daily['rows']}
expected={(m,l,i,'base',p) for m,l,i,p in product(M,S,range(40,60),'ABCDE')}
expected.update(('synthetic','S1',i,v,p) for v in list(V)[1:] for i,p in product(range(40,60),V[v]))
check(set(r)==expected and len(r)==len(daily['rows'])==1600,'Strategy-day coverage')
c=Counter()
for (m,l,i,v,p),a in r.items():
    check(a['pair_hash']==r[m,l,i,v,'E']['pair_hash'],'Unmatched input')
    if m=='road':check(a['pair_hash']==r['straight',l,i,v,p]['pair_hash'],'Road pairing')
    if v not in ('lambda5','lambda10'):check(a['pair_hash']==r[m,l,i,'base',p]['pair_hash'],'Variant pairing')
    cost=.1064*(a['loaded_km']+a['empty_km']+(11*a['reposition_km'] if v=='cost12' else 0))
    check(abs(cost-a['cost_travel'])<1e-7 and abs(a['revenue']-cost-1000-a['profit'])<1e-7,'Cost')
    check(abs(a['served']/a['total_orders']-a['satisfaction'])<1e-10,'Service')
    c.update(a['audit'])
check(c==s['counts'] and c['assign']+c['reposition']==s['optimal_solver_calls']==89743,'Solver totals')
check([sum(a['audit'].get('rejected',0) for (m,l,i,v,p),a in r.items() if m=='road' and p==j) for j in 'DE']==[107,0],'Road guard counts')
# Independent implementation. Average the paired differences over layouts first.
n_stats=0
def audit(stats,m,l,v):
    global n_stats
    layouts=S if l=='avg' else (l,)
    for k,fields in stats.items():
        for f,z in fields.items():
            d=[]
            for i in range(40,60):
                series=[]
                for q in layouts:
                    y=r[m,q,i,v,k[0]][f]
                    if '-' in k:y-=r[m,q,i,v,k[-1]][f]
                    series.append(y*(100 if f=='satisfaction' else 1))
                d.append(statistics.mean(series))
            avg=statistics.mean(d);u=statistics.stdev(d)*2.093024054408263/math.sqrt(20)
            for name,ans in [('mean',avg),('lower',avg-u),('upper',avg+u)]:
                check(math.isclose(z[name],ans,rel_tol=1e-9,abs_tol=1e-7),(m,l,v,k,f,name))
                n_stats+=1
for m in M:
    for l in (*S,'avg'):audit(s['base'][m][l],m,l,'base')
for v in V:audit(s['sensitivity'][v],'synthetic','S1',v)
pdf=fitz.open(paper/'main.pdf')
check(len(pdf)==11,'Pagination')
texts=[re.sub(r'\s+','',p.get_text()).replace('−','-').replace('–','-') for p in pdf]
check(all('??' not in v and '\ufffd' not in v and len(v)>240 for v in texts),'Text')
check('考虑预计需求匹配与主动回充的多仓无人配送空车调配方法' in texts[0] and not any(a in ''.join(texts) for a in ('作者一','单位一','订单撤单','修正版','分别建模','空车布置')),'Front matter')
aux=read(paper/'main.aux');log=read(paper/'main.log')
check(not re.search('Overfull|undefined|Missing character|multiply defined|Warning:|^!',log,re.M),'Typesetting')
check('Warning--' not in read(paper/'main.blg') and read(paper/'main.bbl').count(r'\bibitem[')==22,'References')
pages={key:int(pg) for key,num,pg in re.findall(r'\\newlabel\{((?:tab|fig|eq):[^}]+)\}\{\{(\d+)\}\{(\d+)\}',aux)}
for group,count in [('fig',5),('tab',8),('eq',10)]:
    nums=re.findall(r'\\newlabel\{'+group+r':[^}]+\}\{\{(\d+)\}\{(\d+)\}',aux)
    check([int(v[0]) for v in nums]==list(range(1,count+1)),group)
    check(all(1<=int(v[1])<=len(pdf) for v in nums),group)
def vals(z,d=2):return [f"{z[k]:.{d}f}" for k in ['mean','lower','upper']]
def a(z,d=2):return vals(z,d)[:1]
n_cells=0
def table(name,page,rows):
    global n_cells
    lines=[x for x in read(paper/'sections'/(name+'_rows.tex')).splitlines() if '&' in x]
    check(len(rows)==len(lines),name)
    for want,row in zip(rows,lines):
        cells=re.findall(r'-?\d+\.\d+',row)
        check(want==cells,(name,cells,want))
        for val in cells:check(val in texts[page-1],(page,val))
        n_cells+=len(want)
main=[];overall=[];time=[];sensitivity=[]
for m in M[:2]:
    for l in S:
        q=s['base'][m][l]
        main.append([a(q[p]['profit'],1)[0] for p in 'ABCDE']+vals(q['E-C']['profit'])+a(q['E']['satisfaction'],1))
        for f in ['profit','satisfaction']:
            d=q['E-B'][f]['mean']
            check(f'{d:+.2f}' in texts[pages["fig:nearest"]-1] and f'{d:+.2f}' in read(figs/'fig_nearest_pairs.tex'),'Figure 4')
    for p in 'ABCD':
        q=s['base'][m]['avg']['E-'+p]
        overall.append(vals(q['profit'])+vals(q['satisfaction'])+a(q['served'])+a(q['reposition_km']))
for l in S:
    q=s['base']['road'][l]['E-D']
    time.append(vals(q['profit'])+vals(q['satisfaction'])+a(q['reposition_km'])+vals(s['base']['straight'][l]['E-D']['profit']))
for v in V:
    q=s['sensitivity'][v]
    sensitivity.append(a(q['C']['profit'],1)+a(q['E']['profit'],1)+vals(q['E-C']['profit'],1))
table('main',pages['tab:main'],main)
table('effect',pages['tab:overall'],overall)
table('time',pages['tab:ablate'],time)
table('sensitivity',pages['tab:sensitivity'],sensitivity)
from module_tests import summarize,load as jsonlines
from scipy.optimize import linprog
import numpy as np
mods=load('modules_summary.json')
check(mods==json.loads(json.dumps(summarize(out))),'Module summaries')
extra=jsonlines(out/'modules.jsonl')
check(not {(x['metric'],x['scene'],x['seed'],x['variant'],x['policy']) for x in extra}.intersection(r),'Repeated records')
ablation=[]
for key in ['E-D','M1-D','M2-D','E-M1','M2-V','E-VR','(E-VR)-(M2-V)','E-PR','E-F20','E-F25','E-F30']:
    ablation.append([f"{mods[b]['contrasts'][key]['profit'][k]:.2f}" for b in ('main','confirm') for k in ('mean','lo','hi')])
table('module',pages['tab:modules'],ablation)
robust=[]
for key in ('base','battery80','battery120','orders60','orders100','fleet8','fleet12'):
    d=mods['sensitivity'][key]
    robust.append([f"{d['models'][pol]['profit']:.2f}" for pol in ('D','E')]+[f"{d['contrasts']['E-D']['profit'][k]:.2f}" for k in ('mean','lo','hi')])
table('robust',pages['tab:robust'],robust)
flagged=0
for z in extra:
    check(abs(z['cost_travel']-.1064*(z['loaded_km']+z['empty_km']))<1e-7,'Mileage')
    check(z['cost_fixed']=={'fleet8':800,'fleet12':1200}.get(z['variant'],1000),'Fleet')
    if z['policy']!='PR':continue
    for event in z['coverage']['events']:
        cap={int(k):v for k,v in event['capacities'].items()}
        groups=event['groups']
        arcs=[(v,g) for g,(vs,q) in enumerate(groups) for v in vs if cap.get(v,0)>1.e-10]
        lhs=[[int(v==k) for v,g in arcs] for k in cap]+[[int(g==j) for v,g in arcs] for j in range(len(groups))]
        rhs=list(cap.values())+[q for vs,q in groups]
        independent=0.
        if arcs:
            res=linprog(-np.ones(len(arcs)),A_ub=lhs,b_ub=rhs,method='highs')
            check(res.success,'LP status')
            independent=-res.fun
        check(abs(independent-event['exact'])<1e-6 and event['pr']-independent>1e-5,'Grouped service limit')
        flagged+=1
check(flagged==171,'PR flags')
tr=load('trace_S1_40.json')
case=next(x for x in tr['returns'] if x['t']==960 and x['car']==9)
check(tr['pair_hash']==r['road','S1',40,'base','E']['pair_hash'],'Trajectory pairing')
order=case['orders'][0]
check(order['pickup']==1105 and round(order['placed'])==1092 and round(case['ready'])==1055,'Clock')
values=[case['battery'],case['km'],case['back_energy'],case['threshold'],case['threshold']-case['battery'],order['fee']]
values.extend(route[k] for route in case['routes'] for k in ['approach','delivery','threshold'])
for x in values:check(f'{x:.2f}' in texts[pages['tab:vehicle']-1],('Vehicle value',x))
for f in ['satisfaction','reposition_km']:
    val=s['base']['road']['avg']['E-D'][f]['mean']
    check(texts[0].count(f'{abs(val):.2f}')==2,('Abstract',f))
for batch in ('main','confirm'):
    models=mods[batch]['models']
    for base in ('D','VR'):
        gain=100*(models['E']['profit']/models[base]['profit']-1)
        check(texts[0].count(f'{gain:.2f}%')==2,('Bilingual profit change',batch,base))
check('ExpectedDemandMatchingwithProactiveCharging(EDM-PC)' in texts[0] and '预计需求匹配与主动回充方法（EDM-PC）' in texts[0],'Method name')
check('1.61个百分点' in texts[0] and '1.61percentagepoints' in texts[0],'abstract units')
for m in M[:2]:
    b=s['base'][m]['avg']
    ratio=100*b['E-C']['profit']['mean']/b['C']['profit']['mean']
    check(f'{ratio:.2f}%' in ''.join(texts),'C ratio')
for name in ['fig_scene','fig_suzhou_four_scenes','fig_dispatch_framework','fig_vehicle_trace','fig_nearest_pairs']:
    with fitz.open(figs/(name+'.pdf')) as f:check(len(f)==1 and f[0].rect.width>100,'Figure file')

check([pages['eq:'+k] for k in ['charge','ready','possible','group']]==sorted(pages['eq:'+k] for k in ['charge','ready','possible','group']),'Module order')
for k,i in [('charge',7),('ready',8),('possible',9),('group',10)]:
    check(('\\newlabel{eq:'+k+'}{{'+str(i)+'}') in aux, ('Equation',k))
for mark in ['主动回充检查（PC）','预计需求匹配（EDM）']:
    check(mark in texts[pages['fig:flow']-1],mark)
for mark in ('Baseline+PC','Baseline+EDM','EDM-PC','V+PC'):
    check(mark in texts[pages['tab:modules']-1], ('Ablation names',mark))
check(not re.search(r'M[12]', ''.join(texts).split('参考文献')[0]),'Obsolete module label')
for batch in (range(40,60),range(60,80)):
    charge_counts={pol:sum(x['diagnostic'].get('early_charges',0) for x in extra if x['policy']==pol and x['seed'] in batch) for pol in ('M1','M2')}
    check(charge_counts['M1']>0 and charge_counts['M2']==0,'Module identities')
# Reader-facing terminology and section sequence. Figure labels are audited as rendered in the PDF.
body=''.join(texts).split('参考文献')[0]
banned=['取货期限','取货耗时','到仓时间','到仓耗时','空车布置','空驶费用','空驶成本','调配成本','预计订单量','起单占比','起单比例','需求占比','装货点','补能','回仓时间','取货时间','撤单时限','单车预计产能','可服务时间']
for term in banned:check(term not in body,('Term',term))
for term in ['调配耗时','单车可接单量','预计承接量','预计需求量','取货行驶时间','取货时限','取货截止时刻','调配费用','调配费率','订单满足率','剩余服务时间','平均服务周期','调配里程','预计单均运费','需求比例规则','各仓订单占比','最近仓规则']:
    check(term in body,('Required term',term))
check(not re.search(r'(?<!订单)满足率',body),'Unqualified metric')
sections=re.findall(r'\\@writefile\{toc\}\{\\contentsline \{section\}\{\\numberline \{(\d+)\}',aux)
check(sections==list('123456'),('Section sequence',sections))
check('9号车' in texts[0] and '9号车' in texts[pages['tab:vehicle']-1] and '相关研究' in texts[1],'case')
check('102.65元' in body and '模拟订单' in texts[0] and '主动回充' in texts[0],'boundaries')
check(len(re.findall(r'\\begin\{equation\}', ''.join(read(f) for f in (paper/'sections').glob('*.tex'))))==10,'Equations')
if '--published' in sys.argv:
    for file in list(paper.rglob('*'))+list(figs.glob('*')):
        if file.is_file():check(sha(home.parent/file.relative_to(home/'draft'))==sha(file),str(file))
report=dict(status='PASS',section_count=len(sections),terminology_checked=True,strategy_days=len(r)+len(extra),base_and_sensitivity=len(r),module_records=len(extra),group_lp_checks=flagged,
    original_input_hashes=len(meta['inputs']),main_solves=c['assign']+c['reposition'],audited_statistics=n_stats,auto_table_numbers=n_cells,
    vehicle_checks=len(values),pages=len(pdf),figures=5,tables=8,equations=10,references=22,pdf_sha256=sha(paper/'main.pdf'))
print(json.dumps(report,indent=2))
if '--write-report' in sys.argv:(out/'verification.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf8')
