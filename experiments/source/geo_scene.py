# -*- coding: utf-8 -*-
"""几何合成场景生成器 —— 多装货点版 (学 Ye et al. (2024)，脱离平台数据)。

场景: n_load 个装货点(仓库/DC) + 多个卸货点(分拨点) + 1 个固定充电站(与装货点分离)。
  - 装货点: 分散(环上均布) 或 集中(同一扇区); 每点各自独立 zone, 需求强度 origin_weights 不同。
  - 卸货点: 全图均匀、向内圈集中（60% 位于 0.6R 内），或历史内外圈分层；可聚成片区或逐点运行。
  - 订单 OD: 软引力(距离衰减)——装货点 k 的订单按 exp(-dist/decay) 分给各卸货点,
    使「离装货点近的客户多下单」, 形成软服务区而非硬分区。
  - 充电站: 中央原点, 与所有装货点分离 (相距 0.5R)。

关键改动 (相对单装货点版): OD 起点不再唯一。空车送完货后面临真实的
「回近装货点 vs 远调去高需求装货点」空间选择, 空间错配/空车调配才有实义。

输出 cal 字典, 直接喂给现有 Simulator (多起点 OD 已天然支持)。
"""
import numpy as np


def build_geo_scene(seed, load_mode='spread', spread='uniform',
                    n_load=3, n_unload=25, n_zones=10, R=15.0,
                    base_daily=80, origin_weights=None, decay=None,
                    od_mode='gravity', *, unload_resolution='clustered'):
    rng = np.random.default_rng(seed)

    # 1) 装货点 (n_load 个): 分散(环上均布) 或 集中(第一象限扇区)
    if load_mode == 'spread':
        angs = 2.0 * np.pi * np.arange(n_load) / n_load
    elif load_mode == 'clustered':
        angs = np.linspace(np.pi / 10.0, np.pi / 10.0 + np.pi / 3.0, n_load)
    else:
        raise ValueError("load_mode 只支持 'spread' / 'clustered', 收到 %r" % load_mode)
    load_pts = np.column_stack([0.5 * R * np.cos(angs), 0.5 * R * np.sin(angs)])

    # 1.5) 固定充电站 (1个): 中央原点, 与所有装货点分离 (相距 0.5R)
    charge_pt = np.array([0.0, 0.0])

    # 2) 卸货点 (n_unload 个)
    if spread == 'uniform':
        ang = rng.uniform(0, 2 * np.pi, n_unload)
        rad = R * np.sqrt(rng.uniform(0, 1, n_unload))
        unload_pts = np.column_stack([rad * np.cos(ang), rad * np.sin(ang)])
    elif spread in ('concentrated', 'inner_clustered'):
        # concentrated 保留原内外圈分层配置，供历史实验复现。
        n_in = max(1, round(0.6 * n_unload)) if spread == 'inner_clustered' else max(1, n_unload // 3)
        ang_in = rng.uniform(0, 2 * np.pi, n_in)
        rad_in = 0.6 * R * np.sqrt(rng.uniform(0, 1, n_in))
        pts_in = np.column_stack([rad_in * np.cos(ang_in), rad_in * np.sin(ang_in)])
        n_out = n_unload - n_in
        ang_out = rng.uniform(0, 2 * np.pi, n_out)
        rad_out = R * np.sqrt(rng.uniform(0.36, 1.0, n_out))
        pts_out = np.column_stack([rad_out * np.cos(ang_out), rad_out * np.sin(ang_out)])
        unload_pts = np.vstack([pts_in, pts_out])
    else:
        raise ValueError("spread 只支持 'uniform' / 'inner_clustered' / 'concentrated', 收到 %r" % spread)

    # 3) 装货点和充电站各占一个节点。卸货点可保留原始坐标或聚合为片区。
    if unload_resolution == 'point':
        unload_labels = np.arange(n_unload)
        unload_centers = unload_pts
    elif unload_resolution == 'clustered':
        from sklearn.cluster import KMeans

        n_unload_zones = min(n_zones - n_load - 1, n_unload)
        if n_unload_zones < 1:
            raise ValueError("n_zones 至少需要 n_load + 2 (=%d), 收到 %d" % (n_load + 2, n_zones))
        km = KMeans(n_clusters=n_unload_zones, n_init=10, random_state=seed)
        unload_labels = km.fit_predict(unload_pts)
        unload_centers = km.cluster_centers_
    else:
        raise ValueError("unload_resolution 只支持 'clustered' / 'point'")

    # zone 索引约定: 0..n_load-1 = 装货点; n_load = 充电站; 其余 = 卸货点聚类
    N = n_load + 1 + len(unload_centers)
    load_zones = list(range(n_load))
    charge_zone = n_load
    unload_zone = {u: n_load + 1 + int(unload_labels[u]) for u in range(n_unload)}

    # 4) zone 中心坐标 (与索引一致) -> 距离矩阵
    zone_centers = np.vstack([load_pts, charge_pt.reshape(1, 2), unload_centers])
    D = np.zeros((N, N))
    for i in range(N):
        for j in range(N):
            D[i, j] = round(float(np.linalg.norm(zone_centers[i] - zone_centers[j])), 2)

    # 5) OD (软引力): 装货点 k 的订单按 exp(-dist/decay) 分给各卸货点, 行和 = origin_weights[k]
    if origin_weights is None:
        w = np.array([n_load - k for k in range(n_load)], dtype=float)  # 递减: [n_load,..,1]
        origin_weights = (w / w.sum()).tolist()
    else:
        origin_weights = np.array(origin_weights, dtype=float)
        origin_weights = (origin_weights / origin_weights.sum()).tolist()
    if decay is None:
        decay = 0.5 * R
    od = np.zeros((N, N))
    for k in range(n_load):
        if od_mode == 'gravity':
            raw = np.array([np.exp(-np.linalg.norm(load_pts[k] - unload_pts[u]) / decay)
                            for u in range(n_unload)])
        elif od_mode == 'fixed':
            raw = np.ones(n_unload)
        else:
            raise ValueError("od_mode 只支持 'gravity' / 'fixed', 收到 %r" % od_mode)
        p = raw / raw.sum()
        for u in range(n_unload):
            od[load_zones[k], unload_zone[u]] += origin_weights[k] * p[u]

    # 6) 平均载货行程 (load->unload 全对均值), 用于单车产能 / ρ 口径
    avg_trip = float(np.mean([np.linalg.norm(load_pts[k] - unload_pts[u])
                              for k in range(n_load) for u in range(n_unload)]))

    # 7) lambda: 营业时段 8:00-20:00 均匀
    lam = np.zeros(24)
    for h in range(8, 20):
        lam[h] = 1.0

    # 8) 组装 cal (字段结构与原版一致, 兼容现有 Simulator)
    cal = {
        'zoning': {
            'zones': ['Z%d' % i for i in range(N)],
            'dist_matrix': D.tolist(),
            'od_zone_counts': od.tolist(),
        },
        'lambda_hourly': lam.tolist(),
        'cost': {
            'revenue_per_order': 27.0,      # 平均一口价(占位, 派单用 sim.revenue() 精确算)
            'cost_per_km': 0.8 * 0.133,     # 电费 0.8元/度 × 0.133度/km ≈ 0.106 元/km
            'fixed_cost_per_veh_day': 100.0,
        },
        'vehicle': {
            'mean_speed_kmh': 30.0,
            'energy_rate_pct_per_km': 0.667,  # 100% / 150km
            'n_vehicles_pilot': 3,
        },
        'service_time': {
            'load_mean_min': 20.0, 'load_std_min': 3.0,
            'unload_mean_min': 20.0, 'unload_std_min': 3.0,
        },
        'charge': {'duration_h': 1.0, 'freq_per_day': 1},
        'derived': {
            'service_window_h': [8, 20],
            'avg_trip_dist_km': avg_trip,
            'real_daily_orders': float(base_daily),
            'battery_reserve_pct': 15.0,
        },
        'dispatch': {'lookahead_horizon_min': 60.0, 'wait_penalty_per_min': 0.2},
        '_geo': {'load_mode': load_mode, 'spread': spread, 'R': R,
                 'n_load': n_load, 'n_unload': n_unload, 'n_zones': N,
                 'unload_resolution': unload_resolution,
                 'unload_node_by_point': list(unload_zone.values()),
                 'node_coords': zone_centers.tolist(),
                 'load_zones': load_zones, 'load_zone': load_zones[0],
                 'charge_zone': charge_zone,
                 'origin_weights': origin_weights, 'decay': round(float(decay), 2),
                 'od_mode': od_mode,
                 'avg_trip': round(float(avg_trip), 2)},
    }
    return cal
