# -*- coding: utf-8 -*-
"""
调度策略 (论文 5.1 实验矩阵调度维度):
  1. FCFS          — 先来先服务, 原地等待, 就近可用车分配(无主动调配)
  2. NearestGreedy — 就近贪心, 每时段将订单按就近可用车匹配
  3. MILPScheduler — 本文两阶段滚动模型: 先派单, 再求解空车调配
                     (PuLP + CBC)
                     派车 (订单等车): 默认向前看 H 分钟内将空出的车,
                       目标 max 收入 - 空驶成本 - 等待惩罚
                     空车调配 (车等订单): 前瞻 120 min 期望需求 (本模块不改)

统一接口: decide(sim, t, pending, avail, vehicles) -> (assignments, repos)
  assignments: [(vehicle, order), ...]
  repos:       [(vehicle, target_zone_idx), ...]  (仅 MILP 使用)
"""
import numpy as np


class FCFS:
    """先来先服务 (常规调度基线): 严格按订单到达顺序处理, 每单指派"空闲最久"的车辆,
    不考虑空间距离 (原地等待、被动派单的粗放调度)。不做主动调配。
    -> 空驶里程高, 匹配质量差。"""
    name = 'FCFS'

    def decide(self, sim, t, pending, avail, vehicles, do_reposition=True):
        order_q = sorted(pending, key=lambda o: o.arrival)
        # 空闲最久 = free_at 最小; 稳定按车辆id次序 (不看距离)
        free_pool = sorted(avail, key=lambda v: (v.free_at, v.id))
        assignments = []
        vi = 0
        for o in order_q:
            if vi >= len(free_pool):
                break
            v = free_pool[vi]
            # 撤单判断: 空驶到达时间 > 剩余耐心 → 该单无法及时服务, 跳过
            if sim.travel_min(v.zone, o.o) > sim.patience_min - (t - o.arrival) + 1e-9:
                continue
            assignments.append((v, o)); vi += 1
        return assignments, []


class NearestGreedy:
    """就近贪心 (改进基线): 按到达顺序逐单指派"当前最近"的可用车 (序贯、短视)。
    降低空驶但因逐单贪心, 在供需紧张(单多于车)时会产生次优的全局匹配。无主动调配。"""
    name = 'NearestGreedy'

    def decide(self, sim, t, pending, avail, vehicles, do_reposition=True):
        order_q = sorted(pending, key=lambda o: o.arrival)
        used = set()
        assignments = []
        for o in order_q:
            rem = sim.patience_min - (t - o.arrival)   # 剩余耐心
            best, bestd = None, 1e18
            for v in avail:
                if v.id in used:
                    continue
                # 撤单判断: 空驶到达时间 > 剩余耐心 → 该车不可用
                if sim.travel_min(v.zone, o.o) > rem + 1e-9:
                    continue
                d = sim.D[v.zone, o.o]
                if d < bestd:
                    bestd = d; best = v
            if best is None:
                continue   # 没有车能及时到达, 该单撤单
            assignments.append((best, o)); used.add(best.id)
        return assignments, []


class MILPScheduler:
    """本文优化模型 (论文 4.2 / 5): 每决策时段求解 MILP。

    分配子问题：指派候选车到待服务订单。主文入口显式关闭车辆时间前瞻。
      历史默认开启派车向前看（用于辅助实验）: 候选 = 当前空闲车 ∪ 未来 H 分钟内会空出的车;
      每辆候选带 (就绪时刻, 空出位置), 目标在空驶成本与订单等待之间权衡。
      关闭 enable_dispatch_lookahead 即回到"只派当前空闲车"(消融组 MILP-NoLookahead)。

    空车调配：需求窗口内的 MILP —— 基于给定
      的下一时段各区需求 d_jt 联合求解。本模块不改调配逻辑。

    消融开关:
      enable_reposition=False          -> MILP-AssignOnly (优化派单, 无调配)
      enable_dispatch_lookahead=False  -> MILP-NoLookahead (派车不向前看, 有调配)
    """

    def __init__(self, horizon_lookahead=True, enable_reposition=True,
                 enable_dispatch_lookahead=True, H=None, c_w=None,
                 c_reposition=None, state_dependent=False, rho_threshold=1.0,
                 forecast_origin_weights=None, account_for_reposition_time=True):
        self.lookahead = horizon_lookahead
        self.enable_reposition = enable_reposition
        self.enable_dispatch_lookahead = enable_dispatch_lookahead
        self.H = H          # None -> 用仿真标定 dispatch.lookahead_horizon_min
        self.c_w = c_w      # None -> 用仿真标定 dispatch.wait_penalty_per_min
        self.c_reposition = c_reposition  # None -> 用 c_e; 否则为调配每公里成本
        self.state_dependent = state_dependent  # True: 按 ρ_t 运行时切换前瞻方向
        self.rho_threshold = rho_threshold
        self.forecast_origin_weights = forecast_origin_weights
        self.account_for_reposition_time = account_for_reposition_time
        if state_dependent:
            self.name = 'MILP-StateDependent'
        elif enable_reposition and enable_dispatch_lookahead:
            self.name = 'MILP'
        elif enable_dispatch_lookahead and not enable_reposition:
            self.name = 'MILP-AssignOnly'
        elif enable_reposition and not enable_dispatch_lookahead:
            self.name = 'MILP-NoLookahead'
        else:
            self.name = 'MILP-AssignOnly-NoLookahead'
        try:
            import pulp  # noqa
            self.pulp_ok = True
        except Exception:
            self.pulp_ok = False
        self.reset_diag()

    def reset_diag(self):
        """清零机制触发诊断计数 (每次 sim.run 前调用)。"""
        self.diag = {'n_decide': 0, 'n_candidates': 0, 'n_future_candidates': 0,
                     'n_assign': 0, 'n_future_assign': 0, 'sum_future_wait': 0.0,
                     'n_vehicle_mode': 0, 'n_demand_mode': 0}

    def decide(self, sim, t, pending, avail, vehicles, do_reposition=True):
        if not pending and not avail:
            return [], []
        # 状态依赖: 每个决策时段按实时供需状态 ρ_t 切换前瞻方向
        if self.state_dependent:
            self._set_mode_from_state(pending, avail)
        assignments = self._assign_milp(sim, t, pending, avail, vehicles)
        if not self.enable_reposition or not do_reposition:
            return assignments, []          # 关闭调配 / 非调配步: 车原地等待
        used_v = {v.id for v, o in assignments}
        idle = [v for v in avail if v.id not in used_v]
        repos = self._reposition(sim, t, idle)
        return assignments, repos

    def _set_mode_from_state(self, pending, avail):
        """State-dependent asymmetric lookahead: 按 ρ_t = S_t/(D_t+ε) 切换前瞻方向。
        运力偏紧 (ρ_t<阈值, 车不够): 前瞻"未来车辆可用性"(派车向前看), 不做空车调配。
        运力偏松 (ρ_t≥阈值, 车多): 前瞻"未来需求"(空车调配), 不前瞻未来车辆。"""
        S_t = len(avail)      # 当前空闲车数
        D_t = len(pending)    # 当前待派订单数
        rho_t = S_t / (D_t + 1e-9)
        if rho_t < self.rho_threshold:
            self.enable_dispatch_lookahead = True
            self.enable_reposition = False
            self.diag['n_vehicle_mode'] += 1
        else:
            self.enable_dispatch_lookahead = False
            self.enable_reposition = True
            self.diag['n_demand_mode'] += 1

    def _candidate_pool(self, sim, t, avail, vehicles):
        """派车候选池。向前看: 空闲车 + H 内将空出的车; 关闭时仅当前空闲车。"""
        if self.enable_dispatch_lookahead:
            H = self.H if self.H is not None else sim.dispatch_H
            return sim.dispatch_candidates(t, vehicles, H)
        return [{'v': v, 'ready_at': float(t), 'zone': v.zone, 'delay': 0.0} for v in avail]

    def _match_gain(self, sim, t, cand, o):
        """单对匹配的收益; 不可行 (超时/电量不足) 返回 None。
        等待从现在起算 = 车辆就绪延迟 + 空驶时间, 与空驶里程一起进入目标。
        能源可行: 车辆就绪电量须足以完成空驶+载货, 且任务后电量足以回充
        max(安全储备 SOC_safe, 回充里程 e·d(dest, charge))。
        """
        tt_empty = sim.travel_min(cand['zone'], o.o)
        wait_now = cand['delay'] + tt_empty
        remaining = sim.patience_min - (t - o.arrival)
        if wait_now > remaining + 1e-9:
            return None
        empty = sim.D[cand['zone'], o.o]
        loaded = getattr(o, 'dist_loaded', 0.0)
        energy_need = (empty + loaded) * sim.energy
        return_need = sim.D[o.d, sim.charge_zone] * sim.energy   # 任务后从目的地回充电点
        if cand['v'].battery - energy_need < max(sim.reserve, return_need) + 1e-9:
            return None   # 能源不可行: 任务后电量不足以回充
        cw = self.c_w if self.c_w is not None else sim.c_w
        return sim.revenue(loaded) - sim.c_e * empty - cw * wait_now

    def _assign_milp(self, sim, t, pending, avail, vehicles):
        cands = self._candidate_pool(sim, t, avail, vehicles)
        if pending:
            self.diag['n_decide'] += 1
            self.diag['n_candidates'] += len(cands)
            self.diag['n_future_candidates'] += sum(1 for c in cands if c['delay'] > 1e-9)
        if not pending or not cands:
            return []
        if not self.pulp_ok:
            return self._assign_greedy_fallback(sim, t, pending, cands)
        import pulp
        # max Σ (r - c_e·empty - c_w·wait) y_vo
        # wait = delay + travel_empty (决策可控的增量等待)
        # s.t. 每车至多1单/时段, 每单至多1车; 超时匹配不建变量
        prob = pulp.LpProblem('assign', pulp.LpMaximize)
        V = list(range(len(cands)))
        O = list(range(len(pending)))
        y = {}
        obj = []
        for vi in V:
            for oi in O:
                gain = self._match_gain(sim, t, cands[vi], pending[oi])
                if gain is None:
                    continue
                y[(vi, oi)] = pulp.LpVariable(f'y_{vi}_{oi}', cat='Binary')
                obj.append(gain * y[(vi, oi)])
        if not y:
            return []
        prob += pulp.lpSum(obj)
        for vi in V:
            terms = [y[(vi, oi)] for oi in O if (vi, oi) in y]
            if terms:
                prob += pulp.lpSum(terms) <= 1
        for oi in O:
            terms = [y[(vi, oi)] for vi in V if (vi, oi) in y]
            if terms:
                prob += pulp.lpSum(terms) <= 1
        prob.solve(pulp.PULP_CBC_CMD(msg=0))
        assignments = []
        for (vi, oi), var in y.items():
            if var.value() is not None and var.value() > 0.5:
                assignments.append((cands[vi]['v'], pending[oi]))
                self.diag['n_assign'] += 1
                if cands[vi]['delay'] > 1e-9:
                    self.diag['n_future_assign'] += 1
                    self.diag['sum_future_wait'] += cands[vi]['delay']
        return assignments

    def _assign_greedy_fallback(self, sim, t, pending, cands):
        pairs = []
        for o in pending:
            for c in cands:
                gain = self._match_gain(sim, t, c, o)
                if gain is None:
                    continue
                pairs.append((-gain, c['v'], o))
        pairs.sort(key=lambda x: x[0])
        uv, uo, res = set(), set(), []
        for g, v, o in pairs:
            if v.id in uv or o.id in uo:
                continue
            res.append((v, o)); uv.add(v.id); uo.add(o.id)
        return res

    # 前瞻窗口长度 (min): 空车调配向前看多久的期望需求。
    # 30 min (=1 个决策时段) 只能看到"眼前"下一步, 车在需求低谷期看不到即将到来的高峰,
    # 无法提前预部署 -> 重定位形同虚设。拉长到 120 min (2 h) 让车在低谷期就能"看见"爆发,
    # 在高峰到来前把空车从盈余区调往预期热区 (爆发前预部署), 真正检验重定位价值。
    LOOKAHEAD_MIN = 120.0

    def _expected_demand_next(self, sim, t):
        """前瞻窗口内各区期望需求 d_jt (论文 4.2 已知输入)。
        需求视为已知: 由订单到达过程 (逐小时到达率形状 x 基准 x 强度) 与 OD 起点热度
        推出未来窗 [t+dt, t+dt+LOOKAHEAD_MIN) 内各区的期望起单量。仿真中不含预测模块,
        需求即已知。窗口取 2 h 而非 1 个时段, 使低谷期的车也能看到即将到来的高峰。
        """
        a, b = t + sim.dt, t + sim.dt + self.LOOKAHEAD_MIN
        # 时窗 [a,b) 与各整点小时的重叠, 累加期望起单总量
        exp_total = 0.0
        h = int(a // 60.0)
        while h * 60.0 < b and h < 24:
            lo = max(a, h * 60.0)
            hi = min(b, (h + 1) * 60.0)
            if hi > lo:
                exp_total += sim.hourly_expected[h] * (hi - lo) / 60.0
            h += 1
        if exp_total <= 0:
            return np.zeros(sim.N)
        # 空间分布: 按 OD 起点热度分摊到各区
        origin_heat = sim.od.sum(axis=1)
        if self.forecast_origin_weights is not None:
            weights = np.asarray(self.forecast_origin_weights, dtype=float)
            if (len(weights) != len(sim.cal['_geo']['load_zones'])
                    or np.any(weights < 0) or weights.sum() <= 0):
                raise ValueError('forecast_origin_weights must be nonnegative and match load zones')
            origin_heat = np.zeros(sim.N)
            origin_heat[sim.cal['_geo']['load_zones']] = weights
        if origin_heat.sum() == 0:
            origin_heat = np.ones(sim.N)
        return exp_total * origin_heat / origin_heat.sum()

    def _reposition(self, sim, t, idle):
        """前瞻式空车调配 MILP (论文 4.2 决策变量 x_ijt + 车辆守恒约束)。
        与反应式启发式的本质区别: 不等订单积压, 而是基于已知的下一时段各区期望需求
        d_jt, 让求解器在本时段就决定把闲置车从盈余区 i 调往预期高需求区 j。

        决策变量: x_ij ∈ Z+ = 本时段从区域 i 空驶调配到区域 j 的闲置车数 (含 i=j 原地)。
        目标: max Σ_j r·z_j − Σ_i Σ_j c_e·dist_ij·x_ij
              (z_j = 调配后区域 j 下一时段可承接的期望订单数)
        约束:
          (车辆守恒) Σ_j x_ij = idle_i          每辆闲置车必去某区(或留原地);
                    a_j = Σ_i x_ij               调配后区域 j 的车辆数 = 各区调入之和;
          (需求约束) z_j ≤ d_jt                  完成量不超过期望需求;
          (运力约束) z_j ≤ Σ_i x_ij · cap_ij     按到仓后的剩余时间折算产能；
          (行程约束) 调配超过需求评估窗口的去向不可选。
        目标函数内生地抑制过度调配: 仅当调入带来的边际期望收入 r·Δz 超过空驶成本
        c_e·dist_ij 时求解器才移动车辆 (原地 x_ii 成本为 0), 故无需额外的结构性过剩启发式。
        """
        if not idle:
            return []
        d_next = self._expected_demand_next(sim, t)
        if d_next.sum() <= 0:
            return []
        # 单车在前瞻窗口内的产能 (与 d_next 同窗口 LOOKAHEAD_MIN, 单位一致):
        # 前瞻窗长 / 单车循环时长 (装+卸+平均往返空驶+载货)
        avg_cycle = (sim.load_mean + sim.unload_mean
                     + 2.0 * sim.avg_trip / sim.speed * 60.0)
        cap = self.LOOKAHEAD_MIN / max(avg_cycle, 1.0)
        travel_min = sim.D / sim.speed * 60.0
        route_capacity = np.full_like(travel_min, cap)
        if self.account_for_reposition_time:
            route_capacity *= np.maximum(0.0, 1.0 - travel_min / self.LOOKAHEAD_MIN)
        idle_z = np.zeros(sim.N)
        for v in idle:
            idle_z[v.zone] += 1
        if not self.pulp_ok:
            return self._reposition_greedy_fallback(sim, t, idle, d_next, cap, idle_z,
                                                      route_capacity)

        import pulp
        cr = self.c_reposition if self.c_reposition is not None else sim.c_reposition
        N = sim.N
        prob = pulp.LpProblem('reposition', pulp.LpMaximize)
        x = {}
        for i in range(N):
            for j in range(N):
                ub = idle_z[i] if travel_min[i, j] <= self.LOOKAHEAD_MIN else 0
                x[(i, j)] = pulp.LpVariable(f'x_{i}_{j}', lowBound=0, upBound=ub, cat='Integer')
        z = {j: pulp.LpVariable(f'z_{j}', lowBound=0) for j in range(N)}
        a = {j: pulp.lpSum(x[(i, j)] for i in range(N)) for j in range(N)}
        # Use zone-specific expected revenue from the same distance-based
        # settlement function as the simulator.
        expected_revenue = sim.expected_revenue_by_origin()
        prob += (pulp.lpSum(expected_revenue[j] * z[j] for j in range(N))
                 - pulp.lpSum(cr * sim.D[i, j] * x[(i, j)]
                              for i in range(N) for j in range(N)))
        for i in range(N):
            prob += pulp.lpSum(x[(i, j)] for j in range(N)) == int(idle_z[i])   # 车辆守恒
        for j in range(N):
            prob += z[j] <= d_next[j]                                            # 需求约束
            if self.account_for_reposition_time:
                prob += z[j] <= pulp.lpSum(route_capacity[i, j] * x[(i, j)] for i in range(N))
            else:
                prob += z[j] <= cap * a[j]
        prob.solve(pulp.PULP_CBC_CMD(msg=0))

        # 解 x_ij 还原为具体车辆调度指令 (只输出跨区调配 i!=j, 原地留守不产生指令)
        return self._extract_moves(sim, idle, x)

    def _extract_moves(self, sim, idle, x):
        repos = []
        by_zone = {}
        for v in idle:
            by_zone.setdefault(v.zone, []).append(v)
        N = sim.N
        for i in range(N):
            pool = list(by_zone.get(i, []))
            for j in range(N):
                if i == j:
                    continue
                val = x[(i, j)].value()
                cnt = int(round(val)) if val is not None else 0
                for _ in range(min(cnt, len(pool))):
                    repos.append((pool.pop(), j))
        return repos

    def _reposition_greedy_fallback(self, sim, t, idle, d_next, cap, idle_z, route_capacity):
        """无 PuLP 时的近似: 前瞻式贪心 (非前瞻 MILP 的近似, 亦非反应式启发式)。
        仍基于下一时段期望需求 d_next 而非观测积压: 按"期望缺口 = d_j/cap - 现有闲置车"
        排序缺口区, 从盈余区就近调入, 期望边际收益 (r - c_e·dist) > 0 才移动。
        """
        need = d_next / max(cap, 1e-9)                 # 各区满足期望需求所需车辆数
        deficit_z = need - idle_z                        # >0 缺车, <0 盈余
        cr = self.c_reposition if self.c_reposition is not None else sim.c_reposition
        repos, moved = [], set()
        targets = sorted([j for j in range(sim.N) if deficit_z[j] > 0],
                         key=lambda j: -deficit_z[j])
        for zj in targets:
            cands = [v for v in idle if v.id not in moved
                     and deficit_z[v.zone] < 0
                     and sim.travel_min(v.zone, zj) <= self.LOOKAHEAD_MIN]
            cands.sort(key=lambda v: sim.D[v.zone, zj])
            for v in cands:
                if deficit_z[zj] <= 0:
                    break
                dist = sim.D[v.zone, zj]
                coverage = route_capacity[v.zone, zj] / cap
                if coverage * sim.r - cr * dist > 0:
                    repos.append((v, zj)); moved.add(v.id)
                    deficit_z[zj] -= coverage; deficit_z[v.zone] += 1.0
        return repos
