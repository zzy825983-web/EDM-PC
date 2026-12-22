"""原论文实验。D 为到仓时间基准，E 加入预计需求匹配和主动回充。"""
import os,sys,hashlib,json,argparse,time,platform
from pathlib import Path
from collections import Counter
from concurrent.futures import ProcessPoolExecutor,as_completed
from unittest.mock import patch
for k in ('OMP_NUM_THREADS','MKL_NUM_THREADS','OPENBLAS_NUM_THREADS'):
    os.environ[k]='1'
HOME=Path(__file__).resolve().parent
SRC=HOME/'source'
sys.dont_write_bytecode=True
sys.path.insert(0,str(SRC))
import numpy as np
import pulp
from simulation import Simulator
from delivery import DeliveryScheduler,check_highs
from run_geo_spatial_validation import RuleReposition
from geo_scene import build_geo_scene

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def read(p):return json.loads(p.read_text(encoding='utf8'))
def save(p,obj):
    tmp=p.with_suffix('.pending')
    tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=1),encoding='utf8')
    tmp.replace(p)
LAYOUTS={'S1':('spread','uniform'),'S2':('spread','inner_clustered'),
         'S3':('clustered','uniform'),'S4':('clustered','inner_clustered')}
SPEC=read(SRC/'scenarios.json')['scenes']
VAR={'base':'ABCDE','P10':'ABCE','P30':'ABCE','cost12':'ABCE','lambda5':'CE','lambda10':'CE',
     'uniform':'CE','reverse':'CE'}
FIELDS='profit revenue served satisfaction cost_travel cost_fixed empty_km loaded_km reposition_km total_orders n_reposition'.split()

class AuditSim(Simulator):
    def gen_orders(self):
        self.orders=super().gen_orders()
        return self.orders
    def init_fleet(self):
        vs=super().init_fleet()
        orders=[[o.id,o.arrival,o.o,o.d,o.load_time,o.unload_time] for o in self.orders]
        states=[(v.id,v.zone,v.battery) for v in vs]
        self.pair_key=hashlib.sha256(json.dumps([orders,states]).encode()).hexdigest()
        self.vs=vs
        return vs

class SharedForecastRule(RuleReposition):
    def _reposition(self,sim,t,idle):
        # For the two forecast tests both C and E receive exactly the same prior.
        # Only the allocation rule reads this substitute. Actual orders are frozen.
        if self.rule!='proportional' or self.forecast_origin_weights is None:
            return super()._reposition(sim,t,idle)
        orig=sim.od
        w=np.array(self.forecast_origin_weights,dtype=float)
        adjusted=orig.copy()
        adjusted[:3]*=((w/w.sum())/orig[:3].sum(axis=1))[:,None]
        try:
            sim.od=adjusted
            return super()._reposition(sim,t,idle)
        finally:
            sim.od=orig

def config(metric,s,seed,variant):
    mode,spread=LAYOUTS[s]
    cal=build_geo_scene(seed=seed if metric=='synthetic' else 0,load_mode=mode,spread=spread,
        base_daily=80,unload_resolution='point',decay={'lambda5':5.,'lambda10':10.}.get(variant))
    if metric!='synthetic':
        spec=SPEC[s]; matrix=spec[metric]
        avg=float(np.array(matrix)[:3,4:].mean())
        cal['zoning'].update(dist_matrix=matrix,od_zone_counts=spec['od'])
        cal['_geo'].update(node_coords=spec['xy'],avg_trip=avg)
        cal['derived']['avg_trip_dist_km']=avg
    if variant=='cost12':cal['cost']['reposition_cost_per_km']=12*cal['cost']['cost_per_km']
    return cal

def run_one(metric,s,seed,variant,policy,trace=False,audit_pool=None):
    cal=config(metric,s,seed,variant)
    capacity,scale,fleet={'battery80':(.8,1,10),'battery120':(1.2,1,10),
        'orders60':(1.,.75,10),'orders100':(1.,1.25,10),'fleet8':(1.,1,8),'fleet12':(1.,1,12)}.get(variant,(1.,1,10))
    cal['vehicle']['energy_rate_pct_per_km']/=capacity
    sim=AuditSim(cal,fleet,scale,seed)
    patience={'P10':10,'P30':30}.get(variant,20)
    forecast={'uniform':[1,1,1],'reverse':[1,2,3]}.get(variant)
    if policy in 'BC':
        strategy=SharedForecastRule('nearest' if policy=='B' else 'proportional')
        strategy.forecast_origin_weights=forecast
    else:
        strategy=DeliveryScheduler(policy,forecast)
        strategy.audit_pool=audit_pool
    assert strategy.pulp_ok and pulp.PULP_CBC_CMD().available()
    assert not strategy.enable_dispatch_lookahead
    audit=Counter()
    events=[]
    base_decide=strategy.decide
    def guarded(engine,t,pending,avail,vehicles,do_reposition):
        # Last matching at closing is allowed, new empty trips at closing are not.
        active=do_reposition and t<sim.t_end
        assignments,moves=base_decide(engine,t,pending,avail,vehicles,active)
        vin={v.id for v in avail}
        dispatched={v.id for v,o in assignments}
        assert len(dispatched)==len(assignments)==len({o.id for v,o in assignments})
        assert dispatched<=vin and len({v.id for v,j in moves})==len(moves)
        assert not moves or active
        for v,o in assignments:
            eta=t+sim.travel_min(v.zone,o.o)
            assert eta<=o.arrival+patience+1e-7
            assert v.battery-sim.energy*(sim.D[v.zone,o.o]+o.dist_loaded)>=max(sim.reserve,sim.energy*sim.D[o.d,sim.charge_zone])-1e-7
            if trace:events.append(dict(t=t,veh=v.id,action='assign',node=v.zone,origin=o.o,dest=o.d,order=o.id,
                 arrival=o.arrival,pickup=eta,finish=eta+o.load_time+o.unload_time+o.dist_loaded/sim.speed*60,
                 income=sim.revenue(o.dist_loaded),battery=v.battery))
        accepted=[]
        for v,j in moves:
            assert v.id in vin-dispatched and j in (0,1,2)
            d=sim.D[v.zone,j]
            if v.battery-sim.energy*d < sim.energy*sim.D[j,sim.charge_zone]-1e-8:
                audit['rejected']+=1
                continue
            accepted.append((v,j))
            if trace:events.append(dict(t=t,veh=v.id,action='move',node=v.zone,dest=j,battery=v.battery,km=d,
                reach=t+sim.travel_min(v.zone,j),cost=d*sim.c_reposition))
        if trace and active:
            events.append(dict(t=t,action='snapshot',idle=[(v.id,v.zone,v.battery) for v in avail if v.id not in dispatched],
                accepted=[(v.id,j) for v,j in accepted],proposed=[(v.id,j) for v,j in moves]))
        return assignments,accepted
    strategy.decide=guarded
    orig=pulp.LpProblem.solve
    timings=[];retries=[]
    def checked(problem,*a,**kw):
        start=time.perf_counter()
        status=orig(problem,*a,**kw)
        if status==pulp.LpStatusInfeasible and problem.name=='reposition':
            assert all(co.sense*co.constant>=0 if co.sense else co.constant==0 for co in problem.constraints.values())
            status=orig(problem,pulp.PULP_CBC_CMD(msg=False,options=['preprocess off']))
            assert status==pulp.LpStatusOptimal and problem.valid(1.e-5)
            retries.append(dict(cbc=pulp.value(problem.objective),highs=check_highs(problem)))
        timings.append([problem.name,round(1000*(time.perf_counter()-start),4)])
        if status!=pulp.LpStatusOptimal:raise RuntimeError((metric,s,seed,variant,policy,status))
        audit[problem.name]+=1
        return status
    with patch.object(pulp.LpProblem,'solve',checked):
        result=sim.run(strategy,patience_min=patience)
    assert abs(result['profit']-result['revenue']+result['cost_travel']+result['cost_fixed'])<1e-7
    assert all(o.pickup_time-o.arrival<=patience+1e-7 for o in sim.orders if o.status=='served')
    assert min(v.battery-sim.D[v.zone,sim.charge_zone]*sim.energy for v in sim.vs)>=-1e-6
    row=dict(metric=metric,scene=s,seed=seed,variant=variant,policy=policy,pair_hash=sim.pair_key,
        audit=dict(audit),proactive_charges=getattr(strategy,"returns",[]),solver_ms=timings,retries=retries,**{k:result[k] for k in FIELDS})
    return (row,events) if trace else row

def run_job(job):
    metric,s,seed,variant=job
    rows=[run_one(*job,p) for p in VAR[variant]]
    assert len(set(r['pair_hash'] for r in rows))==1
    return rows
def all_jobs():
    return [(m,s,seed,'base') for seed in range(40,60) for m in ['synthetic','road','straight'] for s in LAYOUTS]+[
        ('synthetic','S1',seed,v) for seed in range(40,60) for v in VAR if v!='base']
def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--workers',type=int,default=8)
    ap.add_argument('--output',default='repeat')
    ap.add_argument('--smoke',action='store_true')
    args=ap.parse_args()
    out=HOME/args.output
    out.mkdir(exist_ok=True)
    parts=out/'parts';parts.mkdir(exist_ok=True)
    previous=read(SRC/'previous_verification.json')['verified_inputs']
    for name,v in previous.items():
        key=Path(name.replace(chr(92),'/')).name
        if key=='experiment.py':key='reference_experiment.py'
        if (SRC/key).exists():assert sha(SRC/key)==v['sha256'],name
    exe=Path(pulp.PULP_CBC_CMD().path)
    meta=dict(python=platform.python_version(),numpy=np.__version__,pulp=pulp.__version__,cbc_sha256=sha(exe),
      inputs={str(p.relative_to(HOME)):sha(p) for p in [Path(__file__).resolve(),*sorted(SRC.glob('*.*'))]},
      variants=VAR,scope='D arrival time, E feasible matching and proactive charging; seeds 40-59; same orders per setting')
    if (out/'meta.json').exists():assert read(out/'meta.json')==meta
    save(out/'meta.json',meta)
    jobs=all_jobs() if not args.smoke else [('road','S1',40,'base'),('synthetic','S1',40,'base'),('synthetic','S1',40,'reverse')]
    def path(job):return parts/('_'.join(map(str,job))+'.json')
    remain=[j for j in jobs if not path(j).exists()]
    start=time.time()
    print(f'{len(remain)}/{len(jobs)} groups pending',flush=True)
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        tasks={pool.submit(run_job,j):j for j in remain}
        for i,f in enumerate(as_completed(tasks),1):
            j=tasks[f]
            try:save(path(j),f.result())
            except Exception as err:print('FAILED',j,repr(err),flush=True)
            if i<=4 or i%5==0:print(f'{i}/{len(remain)} groups, elapsed {time.time()-start:.1f} s',flush=True)
    assert all(path(j).exists() for j in jobs)
    rows=[r for j in jobs for r in read(path(j))]
    save(out/'daily.json',dict(meta=meta,rows=rows))
    print(f'{len(rows)} policy-days completed',flush=True)
if __name__=='__main__':main()
