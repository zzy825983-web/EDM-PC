"""原实验的同批消融、回充阈值、参数变化与留出复核，复用 run.py 和 source/delivery.py。"""
from run import HOME,LAYOUTS,run_one,read,save,sha,FIELDS,ProcessPoolExecutor,as_completed,pulp
import json,sys,itertools,argparse
import numpy as np
from statistics import mean,stdev
from scipy.stats import t as tdist
from math import sqrt
MAIN='A B C D E V M1 M2 VR PR F20 F25 F30'.split()
HELD='D E V M1 M2 VR Time Energy PR F20 F25 F30'.split()
CHANGE='battery80 battery120 orders60 orders100 fleet8 fleet12'.split()
def jobs():
    for seed in range(40,80):
        for s in LAYOUTS:
            for k in (MAIN[5:] if seed<60 else HELD):
                yield s,seed,'base',k
            if seed<50:
                for change in CHANGE:
                    for k in 'DE':yield s,seed,change,k

def load(file):return list(map(json.loads,file.read_bytes().splitlines()))
def ci(a):
    m=mean(a);h=float(tdist.ppf(.975,len(a)-1))*stdev(a)/sqrt(len(a))
    return dict(mean=m,lo=m-h,hi=m+h,positive=sum(x>1e-7 for x in a),n=len(a))
metrics=['profit','satisfaction','reposition_km','served','empty_km','revenue','cost_travel','total_orders']
layouts=list(LAYOUTS)
def describe(rows,tags,ids,contrasts):
    db={(r['scene'],r['seed'],r['policy']):r for r in rows}
    assert len(db)==len(rows)==4*len(ids)*len(tags)
    for s in layouts:
        for seed in ids:
            assert len({(db[s,seed,k]['pair_hash'],db[s,seed,k]['total_orders']) for k in tags})==1
    results={}
    for tag in tags:
        rr=[r for r in rows if r['policy']==tag]
        entry=results[tag]={m:mean(r[m] for r in rr) for m in metrics}
        entry['layout_profit']=[mean(db[s,i,tag]['profit'] for i in ids) for s in layouts]
        if 'proactive_charges' in rr[0]:
            evs=[e for r in rr for e in r['proactive_charges']]
            used=[e for e in evs if e['orders']]
            entry['charge']=dict(n=len(evs),reused=len(used),orders=sum(len(e['orders']) for e in used),
                 minutes_to_next=mean(e['orders'][0]['t']-e['ready'] for e in used) if used else None,
                 late=sum(e['ready']>=1140 for e in evs if not e['orders']),
                 average_charge_km=sum(e['km'] for e in evs)/len(rr))
            entry['solver']={}
            for kind in ('assign','reposition'):
                ms=[v for r in rr for t,v in r['solver_ms'] if t==kind]
                if ms:entry['solver'][kind]=dict(n=len(ms),mean=mean(ms),median=float(np.median(ms)),p95=float(np.percentile(ms,95)),maximum=max(ms))
    pairs={}
    for terms in contrasts:
        terms=terms.split()
        name='-'.join(terms) if len(terms)==2 else '(%s-%s)-(%s-%s)'%tuple(terms)
        stats=pairs[name]={}
        for m in metrics:
            def diff(s,i):
                return sum(sign*db[s,i,k][m] for sign,k in zip((1,-1,-1,1),terms))*(100 if m=='satisfaction' else 1.)
            result=ci([mean(diff(s,i) for s in layouts) for i in ids])
            result['layouts']=[mean(diff(s,i) for i in ids) for s in layouts]
            stats[m]=result
    return dict(models=results,contrasts=pairs)
def bound(cap,groups):
    # Min cut of source -> vehicle -> eligible group -> sink, no optimization library required.
    cars=[v for v,val in cap.items() if val>1e-8]
    best=sum(cap[v] for v in cars);witness=()
    for n in range(1,len(cars)+1):
        for subset in itertools.combinations(cars,n):
            chosen=set(subset)
            cut=sum(cap[v] for v in cars if v not in chosen)+sum(q for allowed,q in groups.items() if chosen.intersection(allowed))
            if cut<best:best,witness=cut,subset
    return best,witness
def extra(job):
    s,i,var,k=job
    audit=[]
    def inspect(t,captures):
        for expr,cap,groups,j in captures:
            q=pulp.value(expr) or 0.
            if q<=1e-7:continue
            c={v:pulp.value(obj) or 0. for v,obj in cap.items()}
            exact,witness=bound(c,groups)
            assert q>=exact-2e-5
            audit.append(None if q-exact<=1e-5 else dict(t=t,depot=j+1,pr=q,exact=exact,excess=q-exact,
                selected=[v+1 for v in c if c[v]>1e-8],subset=[v+1 for v in witness],capacities=c,
                groups=[(eligible,amount) for eligible,amount in groups.items()]))
    r=run_one('road',s,i,var,k,audit_pool=inspect if k=='PR' else None)
    if k=='PR':r['coverage']=dict(positive=len(audit),events=[v for v in audit if v])
    return r

def key(r):return r['scene'],r['seed'],r['variant'],r['policy']
def rerun(folder,workers):
    target=folder/'modules.jsonl'
    folder.mkdir(exist_ok=True,parents=True)
    done={key(r) for r in load(target)} if target.exists() else set()
    with target.open('a',encoding='utf8') as f,ProcessPoolExecutor(max_workers=workers) as pool:
        todo={pool.submit(extra,j):j for j in jobs() if j not in done}
        for n,task in enumerate(as_completed(todo),1):
            row=task.result()
            assert key(row)==todo[task]
            f.write(json.dumps(row,separators=(',',':'))+chr(10));f.flush()
            if n%100==0:print(n,'/',len(todo),flush=True)

def summarize(folder):
    other=load(folder/'modules.jsonl')
    assert len(other)==2080 and set(map(key,other))==set(jobs())
    common=[r for r in read(folder/'daily.json')['rows'] if r['metric']=='road' and r['variant']=='base']
    main=common+[r for r in other if r['variant']=='base' and r['seed']<60]
    hold=[r for r in other if r['seed']>=60]
    assert not {r['pair_hash'] for r in hold}.intersection(r['pair_hash'] for r in main)
    tests=['E D','M1 D','M2 D','E M1','E M2','M2 V','E VR','E VR M2 V','E PR','E F20','E F25','E F30']
    report=dict(main=describe(main,MAIN,range(40,60),tests+['E A','E B','E C']),
             confirm=describe(hold,HELD,range(60,80),tests+['E Time','E Energy','Time VR','Energy VR','PR VR']),
             sensitivity={},group={})
    for var in ['base']+CHANGE:
        rr=[r for r in common+other if r['variant']==var and r['seed']<50 and r['policy'] in ('D','E')]
        report['sensitivity'][var]=describe(rr,['D','E'],range(40,50),['E D'])
    for name,block in [('main',main),('confirm',hold)]:
        cov=[r['coverage'] for r in block if r['policy']=='PR']
        assert len(cov)==80
        report['group'][name]=dict(positive=sum(r['positive'] for r in cov),events=sum(len(r['events']) for r in cov),
            days=sum(bool(r['events']) for r in cov))
    for r in other:
        assert abs(r['profit']-r['revenue']+r['cost_fixed']+r['cost_travel'])<1.e-6
        assert abs(r['satisfaction']-r['served']/r['total_orders'])<1e-7
        for e in r.get('retries',[]):assert abs(e['cbc']-e['highs'])<1.e-5
    report['metadata']=dict(module_rows=len(other),common_rows=len(common),sha256=sha(folder/'modules.jsonl'),
         retries=[key(r) for r in other if r.get('retries')])
    return report

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--output',default='repeat')
    ap.add_argument('--workers',type=int,default=10)
    ap.add_argument('--check',action='store_true')
    args=ap.parse_args()
    folder=HOME/args.output
    if not args.check:rerun(folder,args.workers)
    save(folder/'modules_summary.json',summarize(folder))
