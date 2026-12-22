# -*- coding: utf-8 -*-
"""Paired spatial and forecast checks for multi-origin repositioning."""
import json
import os
import sys
from experiment_repetitions import POINT_METADATA, repetitions, result_path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# Avoid BLAS/OpenMP oversubscription in independent experiment runs.
for _thread_env in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS'):
    os.environ.setdefault(_thread_env, '1')
os.environ.setdefault('LOKY_MAX_CPU_COUNT', '2')
import numpy as np

from geo_scene import build_geo_scene
from simulation import Simulator
from strategies import MILPScheduler


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPS = 20
FLEET = 10
PATIENCE = 20.0


class RuleReposition(MILPScheduler):
    def __init__(self, rule):
        super().__init__(enable_dispatch_lookahead=False)
        self.rule = rule

    def _reposition(self, sim, t, idle):
        load_zones = sim.cal['_geo']['load_zones']
        if self.rule == 'nearest':
            return [(vehicle, target) for vehicle in idle
                    for target in [min(load_zones, key=lambda zone: sim.D[vehicle.zone, zone])]
                    if vehicle.zone != target]

        weights = sim.od.sum(axis=1)[load_zones]
        desired = weights / weights.sum() * len(idle)
        count = np.array([sum(vehicle.zone == zone for vehicle in idle)
                          for zone in load_zones], dtype=float)
        moves = []
        for vehicle in sorted(idle, key=lambda item: item.id):
            if vehicle.zone in load_zones:
                continue
            target_index = max(range(len(load_zones)),
                               key=lambda index: (desired[index] - count[index],
                                                  -sim.D[vehicle.zone, load_zones[index]]))
            target = load_zones[target_index]
            if sim.travel_min(vehicle.zone, target) <= self.LOOKAHEAD_MIN:
                moves.append((vehicle, target))
                count[target_index] += 1
        return moves


def summarize(samples):
    values = np.asarray(samples, dtype=float)
    return {'mean': round(float(values.mean()), 3),
            'ci95': round(float(1.96 * values.std(ddof=1) / np.sqrt(len(values))), 3)}


def run_cell(cal, seed, strategy):
    sim = Simulator(cal, fleet_size=FLEET, demand_intensity=1, seed=seed)
    return sim.run(strategy, patience_min=PATIENCE)


def run_trial(job):
    (load_mode, forecast_case), seed = job
    cal = build_geo_scene(seed=seed, load_mode=load_mode, od_mode='gravity',
                          unload_resolution='point')
    od = np.asarray(cal['zoning']['od_zone_counts'])
    distance = np.asarray(cal['zoning']['dist_matrix'])
    load_zones = cal['_geo']['load_zones']
    destination_weight = od.sum(axis=0) / od.sum()
    geometry = {'loaded_km': float((od * distance).sum() / od.sum()),
                'nearest_return_km': float(destination_weight @ distance[:, load_zones].min(axis=1))}
    weights = np.asarray(cal['_geo']['origin_weights'])
    if forecast_case == 'reversed':
        forecast = weights[::-1].tolist()
    elif forecast_case == 'uniform':
        forecast = np.ones_like(weights).tolist()
    else:
        forecast = None
    strategies = {
        'no_reposition': MILPScheduler(enable_reposition=False, enable_dispatch_lookahead=False),
        'nearest': RuleReposition('nearest'),
        'proportional': RuleReposition('proportional'),
        'milp': MILPScheduler(forecast_origin_weights=forecast, enable_dispatch_lookahead=False),
    }
    return geometry, {name: run_cell(cal, seed, strategy) for name, strategy in strategies.items()}


def summarize_cell(cell, trials):
    load_mode, forecast_case = cell
    names = trials[0][1]
    return {
        'load_mode': load_mode, 'od_mode': 'gravity', 'forecast': forecast_case,
        'geometry': {key: summarize([g[key] for g, _ in trials]) for key in trials[0][0]},
        'strategies': {name: {key: summarize([runs[name][key] for _, runs in trials])
                             for key in ('profit', 'satisfaction', 'reposition_km')} for name in names},
        'milp_profit_advantage': {
            name: summarize([runs['milp']['profit'] - runs[name]['profit'] for _, runs in trials])
            for name in names if name != 'milp'},
    }


def main():
    cells = [('spread', 'correct'), ('clustered', 'correct'),
             ('spread', 'uniform'), ('spread', 'reversed')]
    rows = [summarize_cell(cell, trials) for cell, trials in zip(cells, repetitions(run_trial, cells, REPS))]
    output = {'_meta': {**POINT_METADATA, 'reps': REPS, 'fleet': FLEET, 'patience': PATIENCE},
              'rows': rows}
    with result_path('geo_spatial_validation.json').open('w', encoding='utf-8') as result_file:
        json.dump(output, result_file, ensure_ascii=False, indent=2)


if __name__ == '__main__':
    main()
