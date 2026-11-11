#!/usr/bin/env python3
"""Run four exact searches on matched scenarios and create experiment logs.

Python 3.10+; no third-party packages required. Run --help for options.
Each invocation creates a new CSV, human-readable log, JSONL event log and
JSON metadata file. Existing output files are never appended to or replaced.
"""
from __future__ import annotations
import argparse
import csv
from datetime import datetime, timezone
import hashlib
import json
import logging
import math
import multiprocessing as mp
import os
from pathlib import Path
import platform
import random
import socket
import subprocess
import sys
import time
import uuid

from libs import config, scenario, stop
from libs.scenario import Scenario
from helper.find_best import FindBest
from helper.find_best_parallel import FindBestParallel
from helper.find_best_parallel_local import FindBestParallelLocal
from helper.find_best_cooperative import FindBestCooperative

METHODS = ['Sequential', 'Parallel', 'ParallelLocalBB', 'Cooperative']
FIELDS = [
    'model', 'stops', 'seed', 'route', 'reward_mean', 'reward_max',
    'reward_process_time', 'created_at', 'objective', 'serviced_count',
    'all_serviced', 'unserviced_indices', 'revenue', 'cost', 'workers',
    'use_branch_bound', 'shared_bounds', 'split_depth', 'nodes_visited',
    'branches_pruned', 'tasks_submitted', 'peak_pending_tasks', 'start_method',
    'complete_route_found', 'best_complete_profit', 'best_complete_route',
    'schema_version', 'run_id', 'experiment_key', 'repetition', 'order_index',
    'status', 'error', 'reference_model', 'agrees_with_reference',
    'driver_cost', 'fuel_cost', 'host', 'slurm_job_id', 'slurm_array_task_id',
]


def now():
    return datetime.now(timezone.utc).isoformat()


def make_solver(name, depot, stops, args):
    if name == 'Sequential':
        return FindBest(depot, stops)
    kwargs = dict(workers=args.workers, split_depth=args.split_depth,
                  start_method=args.start_method)
    classes = {'Parallel': FindBestParallel,
               'ParallelLocalBB': FindBestParallelLocal,
               'Cooperative': FindBestCooperative}
    return classes[name](depot, stops, **kwargs)


def signature(solver):
    return (solver.best_reward, tuple(solver.best_route),
            solver.best_complete_reward,
            None if solver.best_complete_route is None
            else tuple(solver.best_complete_route))


def agree(a, b):
    def equal(x, y):
        return x == y or math.isclose(x, y, rel_tol=0, abs_tol=1e-7)
    return equal(a[0], b[0]) and a[1] == b[1] and equal(a[2], b[2]) and a[3] == b[3]


def module_settings(module):
    return {k: v for k, v in vars(module).items()
            if k.isupper() and isinstance(v, (str, int, float, bool, type(None)))}


def cpu_model():
    if sys.platform == 'linux':
        try:
            for line in Path('/proc/cpuinfo').read_text().splitlines():
                if line.lower().startswith(('model name', 'hardware')):
                    return line.partition(':')[2].strip()
        except OSError:
            pass
    if sys.platform == 'darwin':
        try:
            return subprocess.check_output(
                ['sysctl', '-n', 'machdep.cpu.brand_string'],
                text=True, stderr=subprocess.DEVNULL).strip()
        except (OSError, subprocess.SubprocessError):
            pass
    return platform.processor() or platform.machine()


def build_metadata(args, run_id, paths):
    root = Path(__file__).resolve().parent
    files = [Path(__file__), *(root / 'helper').glob('*.py'),
             *(root / 'libs').glob('*.py')]
    hashes = {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
              for p in sorted(files)}
    affinity = sorted(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else None
    settings = dict(truck=module_settings(config),
                    generator=module_settings(scenario),
                    revenue=module_settings(stop))
    # Grouping safeguard, not a guarantee of identical hardware conditions.
    comparable = dict(settings=settings, source_sha256=hashes,
                      workers=args.workers, split_depth=args.split_depth,
                      start_method=args.start_method, python=platform.python_version(),
                      operating_system=platform.system(), machine=platform.machine(),
                      cpu_model=cpu_model(), affinity_count=len(affinity) if affinity else None)
    key = hashlib.sha256(json.dumps(comparable, sort_keys=True).encode()).hexdigest()[:20]
    scheduler_keys = ['SLURM_JOB_ID', 'SLURM_ARRAY_JOB_ID', 'SLURM_ARRAY_TASK_ID',
                      'SLURM_CPUS_PER_TASK', 'SLURM_JOB_NODELIST']
    return dict(schema_version=1, run_id=run_id, experiment_key=key,
                started_at=now(), finished_at=None, status='running',
                completed_rows=0, failed_rows=0,
                expected_rows=len(args.stops) * args.seeds * args.repeats * len(args.models),
                command=sys.argv, arguments=vars(args), files=paths,
                python=sys.version, platform=platform.platform(), host=socket.gethostname(),
                cpu_model=comparable['cpu_model'], logical_cpus=os.cpu_count(),
                affinity_cpus=affinity,
                scheduler={k: os.environ.get(k) for k in scheduler_keys},
                settings=settings, source_sha256=hashes,
                timing='reward_process_time is elapsed wall-clock time inside solver.process(); includes preprocessing, process-pool startup/shutdown, search, reduction and winning-route replay; excludes scenario generation, log writes and scheduler queue time',
                objective='Maximum profit over feasible subsets with depot return. Best all-customer route is tracked separately and preserved in all four methods.',
                ordering='Seeded shuffle of methods per scenario/repetition; methods run one at a time within this invocation.')


def save_metadata(path, metadata):
    target = Path(path)
    temp = target.with_name(target.name + '.tmp')
    temp.write_text(json.dumps(metadata, indent=2, allow_nan=False) + '\n')
    temp.replace(target)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stops', nargs='+', type=int, default=[5, 6])
    parser.add_argument('--seed-start', type=int, default=0)
    parser.add_argument('--seeds', type=int, default=3, help='Number of consecutive scenario seeds')
    parser.add_argument('--repeats', type=int, default=1)
    parser.add_argument('--workers', type=int, default=2)
    parser.add_argument('--split-depth', type=int, default=2)
    parser.add_argument('--start-method', choices=mp.get_all_start_methods(), default='spawn')
    parser.add_argument('--models', nargs='+', choices=METHODS, default=METHODS)
    parser.add_argument('--order-seed', type=int, default=6330)
    parser.add_argument('--output', help='New .csv path; defaults to a timestamped results file')
    args = parser.parse_args(argv)
    if min(args.stops) < 1 or min(args.seeds, args.repeats, args.workers, args.split_depth) < 1:
        parser.error('Stops, seed count, repeats, workers and split depth must be positive.')
    if len(set(args.stops)) != len(args.stops) or len(set(args.models)) != len(args.models):
        parser.error('Do not repeat a stop count or model name.')
    allocation = os.environ.get('SLURM_CPUS_PER_TASK')
    if allocation and allocation.isdigit() and args.workers > int(allocation):
        parser.error('Workers exceed SLURM_CPUS_PER_TASK; increase the allocation or reduce --workers.')
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    output = Path(args.output or f'results/Best-Four-{stamp}.csv').expanduser().resolve()
    if output.suffix.lower() != '.csv':
        parser.error('--output must end in .csv')
    paths = dict(csv=str(output), log=str(output.with_suffix('.log')),
                 events=str(output.with_suffix('.events.jsonl')),
                 metadata=str(output.with_suffix('.metadata.json')))
    for path in paths.values():
        if Path(path).exists():
            parser.error(f'Output exists: {path}. Choose a new --output filename.')
    output.parent.mkdir(parents=True, exist_ok=True)
    run_id = str(uuid.uuid4())
    metadata = build_metadata(args, run_id, paths)
    # Exclusive creation protects the first write too.
    with Path(paths['metadata']).open('x') as f:
        json.dump(metadata, f, indent=2, allow_nan=False)
        f.write('\n')
    logger = logging.getLogger('routing_benchmark')
    logger.handlers.clear()
    logger.setLevel(logging.INFO)
    logger.propagate = False
    formatter = logging.Formatter('%(asctime)sZ %(levelname)s %(message)s', '%Y-%m-%dT%H:%M:%S')
    formatter.converter = time.gmtime
    for handler in [logging.StreamHandler(sys.stdout), logging.FileHandler(paths['log'], mode='x')]:
        handler.setFormatter(formatter)
        logger.addHandler(handler)
    rng = random.Random(args.order_seed)
    references = {}
    status, exit_code = 'failed', 1
    with output.open('x', newline='') as result_file, Path(paths['events']).open('x') as event_file:
        writer = csv.DictWriter(result_file, fieldnames=FIELDS)
        writer.writeheader()
        result_file.flush()
        def event(kind, **details):
            event_file.write(json.dumps(dict(time=now(), event=kind, run_id=run_id, **details), allow_nan=False) + '\n')
            event_file.flush()
        logger.info('Run %s: %s', run_id, ', '.join(args.models))
        logger.info('Expected %d results. CSV: %s', metadata['expected_rows'], output)
        event('run_started', expected_rows=metadata['expected_rows'])
        try:
            for n in args.stops:
                for seed in range(args.seed_start, args.seed_start + args.seeds):
                    for repetition in range(args.repeats):
                        order = list(args.models)
                        rng.shuffle(order)
                        for order_index, name in enumerate(order):
                            base = dict(model=name, stops=n, seed=seed,
                                        repetition=repetition, order_index=order_index,
                                        schema_version=1, run_id=run_id,
                                        experiment_key=metadata['experiment_key'], objective='max_profit',
                                        host=socket.gethostname(), slurm_job_id=os.environ.get('SLURM_JOB_ID'),
                                        slurm_array_task_id=os.environ.get('SLURM_ARRAY_TASK_ID'))
                            logger.info('START %s stops=%d seed=%d repeat=%d', name, n, seed, repetition)
                            event('solver_started', model=name, stops=n, seed=seed, repetition=repetition)
                            try:
                                depot, stops = Scenario(n_stops=n, seed=seed).build_random()
                                solver = make_solver(name, depot, stops, args)
                                solver.process()
                                sig = signature(solver)
                                key = (n, seed)
                                reference_name, expected = references.get(key, (name, sig))
                                matches = agree(expected, sig)
                                stats, result = solver.stats, solver.best_profit
                                row = dict(base, route=json.dumps(solver.best_route),
                                           reward_mean=solver.best_reward, reward_max=solver.best_reward,
                                           reward_process_time=solver.process_time, created_at=now(),
                                           serviced_count=result['serviced_count'], all_serviced=result['all_serviced'],
                                           unserviced_indices=json.dumps(result['unserviced_indices']),
                                           revenue=result['revenue'], cost=result['cost'],
                                           driver_cost=result['driver_cost'], fuel_cost=result['fuel_cost'],
                                           workers=stats.get('workers', 1), use_branch_bound=solver.use_branch_bound,
                                           shared_bounds=stats.get('shared_bounds', False), split_depth=stats.get('split_depth'),
                                           nodes_visited=solver.nodes_visited, branches_pruned=solver.branches_pruned,
                                           tasks_submitted=stats.get('tasks_submitted'), peak_pending_tasks=stats.get('peak_pending_tasks'),
                                           start_method=stats.get('start_method'), complete_route_found=solver.best_complete is not None,
                                           best_complete_profit=solver.best_complete_reward if solver.best_complete is not None else None,
                                           best_complete_route=json.dumps(solver.best_complete_route),
                                           status='ok' if matches else 'mismatch',
                                           error='' if matches else f'Disagrees with {reference_name}',
                                           reference_model=reference_name, agrees_with_reference=matches)
                            except Exception as exc:
                                writer.writerow(dict(base, status='error', error=f'{type(exc).__name__}: {exc}', created_at=now()))
                                result_file.flush()
                                metadata['failed_rows'] += 1
                                event('solver_failed', model=name, stops=n, seed=seed, repetition=repetition, error=str(exc))
                                raise
                            writer.writerow(row)
                            result_file.flush()
                            if not matches:
                                metadata['failed_rows'] += 1
                                event('solution_mismatch', model=name, stops=n, seed=seed, repetition=repetition)
                                raise RuntimeError(f'Route/profit mismatch at stops={n}, seed={seed}: {name} versus {reference_name}')
                            references[key] = (reference_name, expected)
                            metadata['completed_rows'] += 1
                            save_metadata(paths['metadata'], metadata)
                            event('solver_completed', model=name, stops=n, seed=seed,
                                  repetition=repetition, seconds=solver.process_time,
                                  profit=solver.best_reward, nodes_visited=solver.nodes_visited)
                            logger.info('DONE %s stops=%d seed=%d repeat=%d profit=%.2f time=%.6fs nodes=%d [%d/%d]',
                                        name, n, seed, repetition, solver.best_reward, solver.process_time,
                                        solver.nodes_visited, metadata['completed_rows'], metadata['expected_rows'])
            status, exit_code = 'completed', 0
        except KeyboardInterrupt:
            status, exit_code = 'interrupted', 130
            logger.warning('Interrupted; completed CSV rows are retained.')
        except Exception:
            logger.exception('Run failed; completed rows and failure details are retained.')
        finally:
            metadata.update(status=status, finished_at=now())
            save_metadata(paths['metadata'], metadata)
            event('run_finished', status=status, completed_rows=metadata['completed_rows'], failed_rows=metadata['failed_rows'])
            logger.info('Run %s: %d successful results; %d failures.', status, metadata['completed_rows'], metadata['failed_rows'])
    for handler in list(logger.handlers):
        handler.close()
        logger.removeHandler(handler)
    return exit_code


if __name__ == '__main__':
    mp.freeze_support()
    raise SystemExit(main())
