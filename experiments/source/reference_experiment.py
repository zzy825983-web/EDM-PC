"""Four matched Suzhou layouts; five policies; road and same-node line controls.

python -B experiment.py --prepare
python -B experiment.py --smoke
python -B experiment.py --workers 6
"""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch

for key in ('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS'):
    os.environ[key] = '1'
sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent
ROAD = HERE.parent
ROOT = ROAD.parent
sys.path.insert(0, str(ROAD))
from run import AuditedSimulator, RuleReposition, MILPScheduler, build_geo_scene, np, pulp

SCENES = {
    'S1': ('spread', 'uniform'), 'S2': ('spread', 'inner_clustered'),
    'S3': ('clustered', 'uniform'), 'S4': ('clustered', 'inner_clustered'),
}
POLICIES = ('stay', 'nearest', 'proportional', 'original', 'arrival')
METRICS = ('profit', 'satisfaction', 'served', 'total_orders', 'revenue',
           'cost_travel', 'cost_fixed', 'reposition_km', 'empty_km')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, value):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding='utf8')
    temp.replace(path)


def prepare():
    from prepare import load_graph
    from scipy.spatial import cKDTree
    from scipy.spatial.distance import cdist
    from scipy.sparse.csgraph import dijkstra
    import networkx as nx

    snapshot, xy, graph, candidates, strong_size = load_graph()
    base = json.loads((ROAD/'scenarios.json').read_text(encoding='utf8'))['layouts']
    stores = {mode: spec['osm_nodes'][:3] for mode, spec in base.items()}
    charger = base['spread']['osm_nodes'][3]
    uniform = base['spread']['osm_nodes'][4:]
    assert base['clustered']['osm_nodes'][3:] == [charger, *uniform]
    assert all(np.linalg.norm(xy[n]) <= 15 for n in uniform)
    occupied = [charger, *stores['spread'], *stores['clustered']]
    # Geometry chosen once before simulation, using only geometric constraints.
    rng = np.random.default_rng(260902)
    inner = []
    for count, lo, hi in ((15, 0., 9.), (10, 9., 15.)):
        allowed = [n for n in candidates if lo < np.linalg.norm(xy[n]) <= hi]
        tree = cKDTree([xy[n] for n in allowed])
        for _ in range(count):
            for attempt in range(10000):
                angle = rng.uniform(0, 2*np.pi)
                radius = np.sqrt(rng.uniform(lo**2, hi**2))
                target = radius*np.array([np.cos(angle), np.sin(angle)])
                offset, idx = tree.query(target)
                node = allowed[int(idx)]
                if offset <= .6 and min(np.linalg.norm(np.array(xy[node])-xy[n])
                                       for n in occupied+inner) >= .45:
                    inner.append(node)
                    break
            else:
                raise RuntimeError('Could not place a distinct road drop-off node.')
    assert sum(np.linalg.norm(xy[n]) <= 9 for n in inner) == 15
    unloads = {'uniform': uniform, 'inner_clustered': inner}
    needed = sorted(set(occupied+uniform+inner))
    ids = list(graph)
    index = {n:i for i,n in enumerate(ids)}
    adj = nx.to_scipy_sparse_array(graph, nodelist=ids, weight='km', format='csr')
    adj.indices = adj.indices.astype(np.int32)
    adj.indptr = adj.indptr.astype(np.int32)
    selected = [index[n] for n in needed]
    dist = dijkstra(adj, directed=True, indices=selected)[:, selected]
    local = {n:i for i,n in enumerate(needed)}
    result = {'_meta': {'source': snapshot['source'], 'pbf_sha256': snapshot['sha256_pbf'],
        'snapshot_sha256': digest(ROAD/'road_snapshot.json.gz'), 'graph_nodes':len(graph),
        'graph_arcs':graph.number_of_edges(), 'strong_nodes':strong_size,
        'uniform_geography_seed':260901, 'inner_geography_seed':260902,
        'geography_fixed_across_order_days':True, 'origin_weights':[3,2,1],
        'od_rule':'exp(-straight_distance/7.5), frozen across distance models'}, 'scenes':{}}
    for name, (mode, spread) in SCENES.items():
        nodes = stores[mode]+[charger]+unloads[spread]
        assert len(nodes) == len(set(nodes)) == 29
        coords = np.array([xy[n] for n in nodes])
        line = cdist(coords, coords)
        sel = [local[n] for n in nodes]
        road = dist[np.ix_(sel, sel)]
        assert np.isfinite(road).all() and np.all(road+1e-7 >= line)
        assert np.allclose(np.diag(road), 0)
        prob = np.exp(-line[:3,4:]/7.5)
        od = np.zeros_like(line)
        od[:3,4:] = prob/prob.sum(axis=1, keepdims=True)*np.array([.5,1/3,1/6])[:,None]
        result['scenes'][name] = {'load_mode':mode, 'spread':spread, 'nodes':nodes,
            'xy':coords.tolist(), 'straight':line.tolist(), 'road':road.tolist(), 'od':od.tolist()}
    save(HERE/'scenarios.json', result)
    print('Prepared four fixed scenes; inner layout has exactly 15/25 nodes within 9 km.', flush=True)


def make_config(spec, metric):
    cal = build_geo_scene(seed=0, load_mode=spec['load_mode'], spread=spec['spread'],
                          base_daily=80, unload_resolution='point')
    matrix = spec[metric]
    avg = float(np.array(matrix)[:3,4:].mean())
    cal['zoning'].update(dist_matrix=matrix, od_zone_counts=spec['od'])
    cal['_geo'].update(node_coords=spec['xy'], avg_trip=avg)
    cal['derived']['avg_trip_dist_km'] = avg
    return cal


def run_day(job):
    scene, seed = job
    spec = json.loads((HERE/'scenarios.json').read_text(encoding='utf8'))['scenes'][scene]
    rows = []
    for metric in ('straight', 'road'):
        config = make_config(spec, metric)
        for policy in POLICIES:
            sim = AuditedSimulator(config, 10, 1, seed)
            strategy = (RuleReposition(policy) if policy in ('nearest','proportional') else
                MILPScheduler(enable_reposition=policy != 'stay', enable_dispatch_lookahead=False,
                              account_for_reposition_time=policy == 'arrival'))
            assert strategy.pulp_ok and pulp.PULP_CBC_CMD().available()
            decide = strategy.decide
            audit = Counter()
            def checked_decide(*args):
                assignments, moves = decide(*args)
                usable = []
                for v,j in moves:
                    remainder = v.battery-sim.D[v.zone,j]*sim.energy
                    if remainder < sim.D[j,sim.charge_zone]*sim.energy-1e-8:
                        audit['vetoed_reposition'] += 1
                    else:
                        usable.append((v,j))
                return assignments, usable
            strategy.decide = checked_decide
            solve = pulp.LpProblem.solve
            solves = Counter()
            def checked_solve(model, *args, **kw):
                status = solve(model, *args, **kw)
                if status != pulp.LpStatusOptimal:
                    raise RuntimeError(f'{scene}/{seed}/{metric}/{policy}: CBC status {status}')
                solves[model.name] += 1
                return status
            with patch.object(pulp.LpProblem, 'solve', checked_solve):
                result = sim.run(strategy, patience_min=20)
            assert abs(result['profit']-result['revenue']+result['cost_travel']+result['cost_fixed']) < 1e-7
            assert all(o.pickup_time-o.arrival <= 20+1e-7 for o in sim.orders if o.status=='served')
            rows.append({'scene':scene, 'seed':seed, 'metric':metric, 'policy':policy,
                'pair_hash':sim.pair_key, 'optimal_solves':dict(solves), 'energy_audit':dict(audit),
                **{k:result[k] for k in METRICS}})
    assert len({r['pair_hash'] for r in rows}) == 1
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--prepare', action='store_true')
    ap.add_argument('--smoke', action='store_true')
    ap.add_argument('--workers', type=int, default=6)
    args = ap.parse_args()
    if args.prepare:
        prepare()
        return
    if not (HERE/'scenarios.json').exists():
        prepare()
    jobs = [('S1', 0)] if args.smoke else [(s,seed) for seed in range(20) for s in SCENES]
    filename = 'smoke.json' if args.smoke else 'daily.json'
    rows = []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        futures = {pool.submit(run_day, job):job for job in jobs}
        for n, future in enumerate(as_completed(futures), 1):
            rows.extend(future.result())
            save(HERE/(filename+'.partial'), {'completed_groups':n,'total_groups':len(jobs),'rows':rows})
            print(f'{n}/{len(jobs)} paired scene-days; {len(rows)} policy-days', flush=True)
    rows.sort(key=lambda r:(r['scene'],r['seed'],r['metric'],r['policy']))
    paths = [Path(__file__),HERE/'scenarios.json',ROAD/'road_snapshot.json.gz',ROAD/'run.py',
             ROAD/'prepare.py',ROOT/'论文交付/code/strategies.py',ROOT/'论文交付/code/simulation.py',
             ROOT/'论文交付/code/run_geo_spatial_validation.py',ROOT/'论文交付/code/geo_scene.py']
    save(HERE/filename, {'_meta':{'reps':1 if args.smoke else 20,'fleet':10,'base_daily':80,
        'patience':20,'dispatch_lookahead':False,'policies':POLICIES,'metrics':['straight','road'],
        'shared_reposition_energy_check':True,'sha256':{str(p.relative_to(ROOT)):digest(p) for p in paths}},
        'rows':rows})
    print(f'Completed {len(rows)} audited policy-days.', flush=True)


if __name__ == '__main__':
    main()
