"""Run independent seeded cases and stage their result files."""
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

for name in ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS'):
    os.environ[name] = '1'

RESULTS = Path(__file__).resolve().parents[1] / 'results'
POINT_METADATA = {'unload_resolution': 'point', 'unload_nodes': 25, 'total_nodes': 29,
                  'dispatch_lookahead': False, 'reposition_capacity': 'time_after_arrival',
                  'cycle_mode':'depot_od_weighted_directed_roundtrip',
                  'energy_policy':'opportunity',
                  'safety_reserve':'retained_on_arrival_at_charger',
                  'incoming_depot_supply':False}


def repetitions(worker, cases, reps):
    """Return runs in case and seed order so differences can be paired by seed."""
    cases = list(cases)
    jobs = [(case, seed) for case in cases for seed in range(reps)]
    workers = min(len(jobs), int(os.environ.get('GEO_EXPERIMENT_WORKERS', '8')))
    with ProcessPoolExecutor(max_workers=workers) as pool:
        runs = []
        for i, run in enumerate(pool.map(worker, jobs), 1):
            runs.append(run)
            if i % reps == 0:
                print(f'{i}/{len(jobs)} seeded trials complete', flush=True)
    return [runs[i:i+reps] for i in range(0, len(runs), reps)]


def result_path(filename):
    directory = Path(os.environ.get('GEO_EXPERIMENT_RESULTS_DIR', RESULTS))
    directory.mkdir(parents=True, exist_ok=True)
    return directory / filename
