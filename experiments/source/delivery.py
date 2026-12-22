"""D 保留到仓折算，E 在 D 上启用 M1 与 M2。"""
import math
from collections import defaultdict
import numpy as np
import pulp
from strategies import MILPScheduler

def pool(problem,cap,groups,j):
    # PR 的每辆车不能超过它能接的量，全仓不超过至少一辆车能接的总量。
    # 它少了按可接车辆集合细分的共享上限。
    parts=[]
    for v,x in cap.items():
        q=sum(w for allowed,w in groups.items() if v in allowed)
        if q<=1e-12:continue
        z=pulp.LpVariable(f'z_{j}_{v}',lowBound=0,upBound=q)
        problem+=z<=x
        parts.append(z)
    problem+=pulp.lpSum(parts)<=sum(w for allowed,w in groups.items() if allowed)
    return pulp.lpSum(parts)
def buckets(sim,t,H,j,demand,arrivals,mode):
    """把同一仓中可由相同车辆集合服务的预计订单合并。只读分布，绝不读未来订单。"""
    possible=tuple(sorted(arrivals))
    if mode=="V":
        return {possible:float(demand)}
    # 只适用于本实验的 5 分钟时间步及其整数倍的时限，需求在每小时内均匀。
    step=sim.dt
    assert 60%step==0 and sim.patience_min%step==0 and H%step==0
    slots=defaultdict(float)
    for a in np.arange(t+step,min(t+step+H,sim.t_end),step):
        q=float(sim.hourly_expected[int(a//60)]*step/60)
        last=min(a+sim.patience_min,sim.t_end)
        eligible=tuple(v for v in possible if mode=="L" or arrivals[v][0]<=last+1e-9)
        slots[eligible]+=q
    by_energy=defaultdict(float)
    for u in np.flatnonzero(sim.od[j]):
        needed=sim.energy*sim.D[j,u]+max(sim.reserve,sim.energy*sim.D[u,sim.charge_zone])
        eligible=tuple(v for v in possible if mode=="T" or arrivals[v][1]>=needed+1e-9)
        by_energy[eligible]+=float(sim.od[j,u])
    total=sum(slots.values())*sum(by_energy.values())
    q=defaultdict(float)
    for timed,wt in slots.items():
        for powered,wu in by_energy.items():
            key=tuple(v for v in timed if v in powered)
            q[key]+=float(demand)*wt*wu/total
    assert abs(sum(q.values())-demand)<1e-7
    return q

def allocate(problem,cap,groups,j):
    """每辆车的总份额不超过到仓产能。每组需求由可接车辆共享，空集合不计收入。"""
    by_vehicle=defaultdict(list)
    portions=[]
    for g,(eligible,quantity) in enumerate(sorted(groups.items())):
        if not eligible or quantity<=1e-12: continue
        parts=[]
        for v in eligible:
            y=pulp.LpVariable(f'y_{j}_{g}_{v}',lowBound=0)
            parts.append(y)
            by_vehicle[v].append(y)
        problem+=pulp.lpSum(parts)<=quantity
        portions.extend(parts)
    for v,terms in by_vehicle.items():
        problem+=pulp.lpSum(terms)<=cap[v]
    return pulp.lpSum(portions)

class DeliveryScheduler(MILPScheduler):
    """M1、M2 表示仅加入单个模块的消融。"""
    def __init__(self,policy,forecast_origin_weights=None):
        assert policy in ('A','D','E','M1','M2','V','VR','Time','Energy','F20','F25','F30','PR')
        super().__init__(enable_reposition=policy!='A',enable_dispatch_lookahead=False,
                         account_for_reposition_time=True,forecast_origin_weights=forecast_origin_weights)
        self.policy=policy
        self.mode={'V':'V','VR':'V','Time':'T','Energy':'L'}.get(policy,'G')
        self.returns=[]
        self.after_charge={}
        self.threshold=None
        self.audit_pool=None

    def decide(self,sim,t,pending,avail,vehicles,do_reposition=True):
        if self.policy in ('A','D','M2','V'):
            return super().decide(sim,t,pending,avail,vehicles,do_reposition)
        if self.threshold is None:
            self.threshold=[min(sim.energy*(sim.D[i,j]+sim.D[j,u])
                        +max(sim.reserve,sim.energy*sim.D[u,sim.charge_zone])
                        for j,u in zip(*np.nonzero(sim.od))) for i in range(sim.N)]
        available=[]
        for v in avail:
            level=float(self.policy[1:]) if self.policy.startswith('F') else self.threshold[v.zone]
            km=sim.D[v.zone,sim.charge_zone]
            ready=t+km*60/sim.speed+sim.charge_dur
            if v.battery<level+1.e-9 and ready<=sim.t_end:
                assert v.battery>=km*sim.energy-1.e-7
                rec=dict(car=v.id+1,node=v.zone,t=t,battery=v.battery,threshold=self.threshold[v.zone],
                         ready=ready,km=km,orders=[])
                self.returns.append(rec)
                self.after_charge[v.id]=rec
                v.empty_km+=km
                v.zone=sim.charge_zone
                v.charging_until=ready
                v.battery=100.
            else:available.append(v)
        assignments,moves=super().decide(sim,t,pending,available,vehicles,do_reposition)
        for v,o in assignments:
            if v.id in self.after_charge:
                ev=self.after_charge[v.id]
                assert t>=ev['ready']
                ev['orders'].append(dict(id=o.id,t=t,placed=o.arrival,pickup=t+sim.travel_min(v.zone,o.o),
                                         depot=o.o+1,fee=sim.revenue(o.dist_loaded)))
        return assignments,moves

    def _reposition(self,sim,t,idle):
        if self.policy in ('A','D','M1'):return super()._reposition(sim,t,idle)
        captures=[]
        if not idle:return []
        demand=self._expected_demand_next(sim,t)
        depots=list(map(int,np.flatnonzero(demand)))
        if not depots:return []
        H=self.LOOKAHEAD_MIN
        cycle=sim.load_mean+sim.unload_mean+2*sim.avg_trip/sim.speed*60
        fare=sim.expected_revenue_by_origin()
        model=pulp.LpProblem("reposition",pulp.LpMaximize)
        x={};cost=[];income=[]
        for j in depots:
            avail={};cap={}
            for v in idle:
                km=sim.D[v.zone,j]
                minutes=km*60/sim.speed
                b=v.battery-sim.energy*km
                if minutes>H or b<sim.energy*sim.D[j,sim.charge_zone]-1e-8:continue
                x[v.id,j]=pulp.LpVariable(f'x_{v.id}_{j}',cat="Binary")
                cap[v.id]=max(0.,H-minutes)/cycle*x[v.id,j]
                first=t+max(1,math.ceil(minutes/sim.dt-1e-10))*sim.dt
                avail[v.id]=(first,b)
                cost.append(sim.c_reposition*km*x[v.id,j])
            groups=buckets(sim,t,H,j,demand[j],avail,self.mode)
            covered=(pool if self.policy=='PR' else allocate)(model,cap,groups,j)
            if self.audit_pool is not None:captures.append((covered,cap,groups,j))
            income.append(fare[j]*covered)
        for v in idle:
            # 未选中任何仓时等待。已在仓内等待也可选本仓，费用为零。
            model+=pulp.lpSum(x[v.id,j] for j in depots if (v.id,j) in x)<=1
        model+=pulp.lpSum(income)-pulp.lpSum(cost)
        model.solve(pulp.PULP_CBC_CMD(msg=False,threads=None))
        if model.status!=pulp.LpStatusOptimal:raise RuntimeError(model.status)
        if self.audit_pool is not None:self.audit_pool(t,captures)
        return [(v,j) for v in idle for j in depots if (v.id,j) in x
                and (x[v.id,j].value() or 0)>.5 and v.zone!=j]


def check_highs(problem):
    """独立核对 CBC 重试解。目标常数在两端相消。"""
    from scipy.optimize import milp,Bounds,LinearConstraint
    vs=problem.variables()
    cs=list(problem.constraints.values())
    c=np.array([problem.sense*problem.objective.get(v,0.) for v in vs])
    mat=np.array([[row.get(v,0.) for v in vs] for row in cs])
    lb=[-co.constant if co.sense>=0 else -np.inf for co in cs]
    ub=[-co.constant if co.sense<=0 else np.inf for co in cs]
    res=milp(c,integrality=[int(v.isInteger()) for v in vs],
        bounds=Bounds([v.lowBound if v.lowBound is not None else -np.inf for v in vs],
                      [v.upBound if v.upBound is not None else np.inf for v in vs]),
        constraints=LinearConstraint(mat,lb,ub),options={'mip_rel_gap':0.0})
    assert res.success and abs(res.fun-c@np.array([v.value() for v in vs]))<1e-5
    return float(problem.sense*res.fun+problem.objective.constant)
