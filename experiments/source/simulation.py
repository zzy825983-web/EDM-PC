# -*- coding: utf-8 -*-
"""
无人车运力调度离散事件仿真核心 (论文 3.2 仿真逻辑)
时间粒度: 决策时段 Δt (默认 5 min), 滚动时域决策。
空间粒度: 区域/站点级 (calibration.json 中的 zoning)。

三种调度策略在 strategies.py 中实现, 本模块提供:
  - 订单生成器 (时段到达率 + OD 抽样), 保留真实标定的时段形状与OD不均衡
  - 车辆状态机 (行驶/装卸/充电, 电量消耗)
  - 指标记录 (需求满足率/空驶率/利用率/系统利润/响应时间)
"""
import json, os, math, random
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_cal():
    with open(os.path.join(ROOT, 'calibration.json'), encoding='utf-8') as f:
        return json.load(f)


class Order:
    __slots__ = ('id', 'arrival', 'o', 'd', 'assign_time', 'pickup_time',
                 'complete_time', 'status', 'dist_loaded', 'load_time', 'unload_time')

    def __init__(self, oid, arrival, o, d, dist_loaded, load_time, unload_time):
        self.id = oid
        self.arrival = arrival          # 到达时刻(min)
        self.o = o                       # 起点区域索引
        self.d = d                       # 终点区域索引
        self.dist_loaded = dist_loaded   # 载货行驶距离(km)
        self.load_time = load_time
        self.unload_time = unload_time
        self.assign_time = None
        self.pickup_time = None          # 车辆到达取货点时刻
        self.complete_time = None
        self.status = 'pending'          # pending / served / lost


class Vehicle:
    __slots__ = ('id', 'zone', 'free_at', 'battery', 'empty_km', 'loaded_km',
                 'busy_min', 'served', 'charging_until', 'reposition_km')

    def __init__(self, vid, zone):
        self.id = vid
        self.zone = zone
        self.free_at = 0.0
        self.battery = 100.0
        self.empty_km = 0.0
        self.loaded_km = 0.0
        self.reposition_km = 0.0
        self.busy_min = 0.0
        self.served = 0
        self.charging_until = -1.0

    def available(self, t):
        return self.free_at <= t and self.charging_until <= t


class Simulator:
    """单日仿真。给定策略对象 (含 .assign / .reposition 接口)。"""

    def __init__(self, cal, fleet_size, demand_intensity, seed,
                 base_daily_orders=None, dt=5.0, reposition_every=30.0):
        self.cal = cal
        self.N = len(cal['zoning']['zones'])
        self.zones = cal['zoning']['zones']
        self.D = np.array(cal['zoning']['dist_matrix'])         # 区域间距离(km)
        self.od = np.array(cal['zoning']['od_zone_counts'], dtype=float)
        self.lam = np.array(cal['lambda_hourly'])                # 逐小时到达率形状
        self.fleet = fleet_size
        self.intensity = demand_intensity
        # P0 修正: base_daily 禁止硬编码。默认从标定读"真实日均订单量"(=Σλ(t)=5 单/天),
        # 该值由 calibrate.py 从标定 Excel 逐时明细自动求和得到, 而非写死的 80。
        # intensity 是相对该真实基准的明示扩展倍数 (x1=5, x4=20, x8=40, x16=80 单/天)。
        if base_daily_orders is None:
            base_daily_orders = float(cal['derived']['real_daily_orders'])
        self.base_daily = base_daily_orders
        self.dt = dt
        self.reposition_every = reposition_every
        self.rng = random.Random(seed)
        self.nprng = np.random.default_rng(seed)
        self.service_rng = np.random.default_rng(seed + 1000003)

        c = cal['cost']
        self.r = c['revenue_per_order']
        self.c_e = c['cost_per_km']
        self.c_fix = c['fixed_cost_per_veh_day']
        self.c_reposition = c.get('reposition_cost_per_km', c['cost_per_km'])
        self.speed = cal['vehicle']['mean_speed_kmh']            # km/h
        self.energy = cal['vehicle']['energy_rate_pct_per_km']   # %/km
        st = cal['service_time']
        self.load_mean = st['load_mean_min']
        self.load_std = st['load_std_min']
        self.unload_mean = st['unload_mean_min']
        self.unload_std = st['unload_std_min']
        self.charge_dur = cal['charge']['duration_h'] * 60.0
        self.reserve = cal['derived']['battery_reserve_pct']
        # 充电点 = 装货点所在片区 (几何场景); 平台数据回退到 0 区
        _geo = cal.get('_geo', {})
        self.charge_zone = int(_geo.get('charge_zone', _geo.get('load_zone', 0)))
        w = cal['derived']['service_window_h']
        self.t_start = w[0] * 60.0
        self.t_end = w[1] * 60.0
        self.avg_trip = cal['derived']['avg_trip_dist_km']
        # 派车向前看 (订单等车场景): H = 把多远的快空出车纳入候选; c_w = 等待 1 min 折算成本
        disp = cal.get('dispatch', {})
        self.dispatch_H = float(disp.get('lookahead_horizon_min', 60.0))
        self.c_w = float(disp.get('wait_penalty_per_min', 0.5))
        self.patience_min = 180.0

        # OD 概率矩阵 (保留真实空间不均衡)
        odm = self.od.copy()
        if odm.sum() == 0:
            odm = np.ones((self.N, self.N))
        self.od_prob = (odm / odm.sum()).flatten()

        # 逐小时到达率 -> 缩放到运营场景基准 base_daily (保留形状), 再乘需求强度
        shape = self.lam / self.lam.sum() if self.lam.sum() > 0 else np.ones(24) / 24
        self.hourly_expected = shape * self.base_daily * self.intensity

    def veh_daily_capacity(self):
        """单车理论日产能 (单/天): 有单时段时长 / 单车完成一单的平均循环时长。
        循环 = 装货 + 卸货 + 平均往返(取货空驶 + 载货) 行驶时间。用于计算供需比 ρ。
        注意: 用"有单时段"(λ(t)>0 的小时数)而非服务窗口(8-22点, 14h)——
        订单只在 11-17 点到达, 用 14h 会高估产能、ρ 偏大。"""
        cycle_min = (self.load_mean + self.unload_mean
                     + 2.0 * self.avg_trip / self.speed * 60.0)
        online_hours = int(np.sum(self.lam > 0))   # 有单时段 = λ(t)>0 的小时数 (试点约 6h)
        online_min = online_hours * 60.0
        return online_min / max(cycle_min, 1.0)

    def demand_daily(self):
        """本场景日订单量 (单/天) = 真实基准 x 扩展倍数。"""
        return self.base_daily * self.intensity

    def supply_demand_ratio(self):
        """供需比 ρ = 车队日产能 / 日需求。ρ<1 供不应求(调度紧张), ρ>1 运力过剩。"""
        dd = self.demand_daily()
        return (self.fleet * self.veh_daily_capacity()) / dd if dd > 0 else float('inf')

    def travel_min(self, i, j):
        return self.D[i, j] / self.speed * 60.0

    def charge_travel_min(self, zone):
        """空驶回充电点(装货点)的行驶时间 (min)。"""
        return self.travel_min(zone, self.charge_zone)

    def revenue(self, dist):
        """一口价(线性插值): ≤10km 19元; 10-20km 22→32元; 20-30km 32→45元; >30 无效(取45)."""
        if dist <= 10.0:
            return 19.0
        if dist <= 20.0:
            return 22.0 + (dist - 10.0) * (32.0 - 22.0) / 10.0
        if dist <= 30.0:
            return 32.0 + (dist - 20.0) * (45.0 - 32.0) / 10.0
        return 45.0

    def expected_revenue_by_origin(self):
        """Expected loaded-order revenue for each loading zone.

        Repositioning is decided before the exact next order is known.  Use
        the same distance-based revenue function as settlement, averaged over
        the OD distribution of each loading zone.
        """
        expected = np.zeros(self.N, dtype=float)
        for i in range(self.N):
            row = self.od[i].astype(float)
            total = float(row.sum())
            if total <= 0:
                continue
            for j, weight in enumerate(row):
                if weight <= 0:
                    continue
                dist = float(self.D[i, j])
                if i == j:
                    dist = max(dist, self.avg_trip * 0.4)
                expected[i] += (weight / total) * self.revenue(dist)
        return expected

    def ready_info(self, v, t):
        """候选车的就绪时刻与空出位置。
        空闲车: delay=0, 位置=当前 zone;
        忙车: delay=剩余任务时间, 位置=当前任务目的地 (派单时 zone 已更新为目的地);
        若空出前需充电, 就绪时刻含"空驶回充电点 + 充电"时长, 位置=充电点(装货点)。
        """
        ready_at = max(float(v.free_at), float(t))
        ready_zone = v.zone
        if v.charging_until > ready_at:
            ready_at = float(v.charging_until)
            ready_zone = self.charge_zone
        elif v.battery < max(self.reserve, self.D[v.zone, self.charge_zone] * self.energy):
            ready_at = ready_at + self.charge_travel_min(v.zone) + self.charge_dur
            ready_zone = self.charge_zone
        return ready_at, ready_zone

    def dispatch_candidates(self, t, vehicles, H):
        """派车候选: 当前空闲车 + 未来 H 分钟内会空出来的车。"""
        cands = []
        for v in vehicles:
            ready_at, zone = self.ready_info(v, t)
            delay = ready_at - t
            if delay <= H + 1e-9:
                cands.append({'v': v, 'ready_at': ready_at, 'zone': zone, 'delay': delay})
        return cands

    def gen_orders(self):
        orders = []
        oid = 0
        for h in range(24):
            exp = self.hourly_expected[h]
            if exp <= 0:
                continue
            n = self.nprng.poisson(exp)
            for _ in range(int(n)):
                t = h * 60.0 + self.rng.random() * 60.0
                flat = self.nprng.choice(len(self.od_prob), p=self.od_prob)
                i, j = divmod(int(flat), self.N)
                dist = self.D[i, j]
                if i == j:
                    dist = max(dist, self.avg_trip * 0.4)
                load_time = max(0.1, self.service_rng.normal(self.load_mean, self.load_std))
                unload_time = max(5.0, self.service_rng.normal(self.unload_mean, self.unload_std))
                orders.append(Order(oid, t, i, j, dist, load_time, unload_time))
                oid += 1
        orders.sort(key=lambda o: o.arrival)
        return orders

    def init_fleet(self):
        # 车辆按区域OD起点热度分布初始位置
        origin_heat = self.od.sum(axis=1)
        if origin_heat.sum() == 0:
            origin_heat = np.ones(self.N)
        p = origin_heat / origin_heat.sum()
        vehicles = []
        for k in range(self.fleet):
            z = int(self.nprng.choice(self.N, p=p))
            vehicles.append(Vehicle(k, z))
        return vehicles

    def run(self, strategy, patience_min=180.0):
        self.patience_min = patience_min
        orders = self.gen_orders()
        vehicles = self.init_fleet()
        total_orders = len(orders)
        pending = []
        idx = 0
        t = self.t_start
        served = 0
        revenue = 0.0
        n_reposition = 0
        resp_times = []
        wait_times = []

        while t <= self.t_end:
            # 1. 加入本时段到达订单
            while idx < len(orders) and orders[idx].arrival <= t:
                pending.append(orders[idx]); idx += 1
            # 2. 过期未服务订单 (等待超过耐心 或 超出服务窗且无法完成)
            still = []
            for o in pending:
                if t - o.arrival > patience_min:
                    o.status = 'lost'
                else:
                    still.append(o)
            pending = still
            # 3. 电量检查: 低电量车辆须空驶回充电点(装货点)充电
            for v in vehicles:
                return_need = self.D[v.zone, self.charge_zone] * self.energy
                if v.battery < max(self.reserve, return_need) and v.charging_until <= t and v.free_at <= t:
                    d_charge = self.D[v.zone, self.charge_zone]
                    tt_charge = self.charge_travel_min(v.zone)
                    v.empty_km += d_charge
                    v.zone = self.charge_zone
                    v.charging_until = t + tt_charge + self.charge_dur
                    v.battery = 100.0
            # 4. 策略决策: 分配(每步) + 调配(每 reposition_every 分钟)
            avail = [v for v in vehicles if v.available(t)]
            do_reposition = (int(t) % int(self.reposition_every) == 0)
            assignments, repos = strategy.decide(self, t, pending, avail, vehicles,
                                                do_reposition)
            # 5. 执行分配 (时间线接续: 忙车先干完手头单/充电, 再接新单, 不覆盖当前任务)
            assigned_ids = set()
            for (v, o) in assignments:
                ready_at, ready_zone = self.ready_info(v, t)
                empty_d = self.D[ready_zone, o.o]
                loaded_d = o.dist_loaded
                tt_empty = self.travel_min(ready_zone, o.o)
                tt_loaded = loaded_d / self.speed * 60.0
                load_t = o.load_time
                unload_t = o.unload_time
                dur = tt_empty + tt_loaded + load_t + unload_t
                start_at = ready_at
                v.free_at = start_at + dur
                v.busy_min += dur
                v.empty_km += empty_d
                v.loaded_km += loaded_d
                v.battery -= (empty_d + loaded_d) * self.energy
                v.zone = o.d
                v.served += 1
                o.status = 'served'
                o.assign_time = t
                o.pickup_time = start_at + tt_empty
                o.complete_time = start_at + dur
                resp_times.append(t - o.arrival)
                wait_times.append(o.pickup_time - o.arrival)
                served += 1
                revenue += self.revenue(loaded_d)
                assigned_ids.add(o.id)
            pending = [o for o in pending if o.id not in assigned_ids]
            # 6. 执行空车调配 (仅 MILP 策略返回非空)
            for (v, zj) in repos:
                d = self.D[v.zone, zj]
                tt = self.travel_min(v.zone, zj)
                v.free_at = t + tt
                v.empty_km += d
                v.reposition_km += d
                v.battery -= d * self.energy
                v.zone = zj
            n_reposition += len(repos)
            t += self.dt

        # 末尾: 未服务的 pending 记为 lost
        for o in pending:
            if o.status == 'pending':
                o.status = 'lost'

        # 指标汇总
        total_empty = sum(v.empty_km for v in vehicles)
        total_loaded = sum(v.loaded_km for v in vehicles)
        total_km = total_empty + total_loaded
        online_min = (self.t_end - self.t_start)
        total_busy = sum(v.busy_min for v in vehicles)
        total_reposition = sum(v.reposition_km for v in vehicles)
        cost_travel = (total_km - total_reposition) * self.c_e + total_reposition * self.c_reposition
        cost_fixed = self.fleet * self.c_fix
        profit = revenue - cost_travel - cost_fixed
        return {
            'fleet': self.fleet,
            'intensity': self.intensity,
            'demand_daily': self.demand_daily(),
            'rho': self.supply_demand_ratio(),
            'total_orders': total_orders,
            'served': served,
            'satisfaction': served / total_orders if total_orders else 0.0,
            'empty_km': total_empty,
            'loaded_km': total_loaded,
            'reposition_km': total_reposition,
            'n_reposition': n_reposition,
            'total_km': total_km,
            'empty_ratio': total_empty / total_km if total_km > 0 else 0.0,
            'utilization': total_busy / (self.fleet * online_min) if self.fleet else 0.0,
            'revenue': revenue,
            'cost_travel': cost_travel,
            'cost_fixed': cost_fixed,
            'profit': profit,
            'avg_response_min': float(np.mean(resp_times)) if resp_times else 0.0,
            'avg_wait_min': float(np.mean(wait_times)) if wait_times else 0.0,
            'p50_wait_min': float(np.percentile(wait_times, 50)) if wait_times else 0.0,
            'p90_wait_min': float(np.percentile(wait_times, 90)) if wait_times else 0.0,
        }
