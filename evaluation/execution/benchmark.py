#!/usr/bin/env python3
"""Measure Jouko's SAT and ASP pipelines in new processes on Linux."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import random
import shutil
import signal
import subprocess
import sys
import time

from evaluation.inputs.grammar import parse_formula, parse_instance
from evaluation.inputs.validate import contained_path
from evaluation.shared.common import digest, json_bytes
from .config import resolve_config
from evaluation.shared.records import PIPELINE_SCHEMA_VERSION, compact_pipeline_record, compact_case
from .execution_plan import job
from .solvers import KISSAT_OPTIONS, CLINGO_OPTIONS

from evaluation import ROOT, source_files
WORKER = Path(__file__).with_name('benchmark_worker.py')
DEFAULTS = dict(jouko='jouko-exe', kissat='kissat', wall_seconds=60., memory_mib=4096,
                sample_seconds=.01, repetitions=3, order='random', order_seed=2026,
                solver_seed=0, constancy='dependence')


def executable(value):
    result = shutil.which(value)
    if not result:
        raise ValueError(f'executable not found: {value}')
    return str(Path(result).resolve())


def describe(case, suite):
    """Load input details before timing starts."""
    formula = parse_formula((suite / case['files']['formula']['path']).read_text())
    instance = parse_instance((suite / case['files']['instance']['path']).read_text(), formula)
    descriptor = dict(
        case,
        actual_team_size=len({tuple(row) for row in instance['rows']}),
        actual_team_width=len(instance['variables']),
        actual_domain_size=len(instance['domain']),
    )
    return compact_case(descriptor)


def tree_rss(group):
    """Sum current resident memory for all processes in the worker's group."""
    total = 0
    page_bytes = os.sysconf('SC_PAGE_SIZE')
    for entry in Path('/proc').iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / 'stat').read_text()
            # The command name can contain spaces and parentheses. Fields after
            # its closing parenthesis start with state (field 3 in proc_pid_stat).
            fields = stat[stat.rfind(')') + 2:].split()
            if int(fields[2]) == group:
                total += int(fields[21]) * page_bytes
        except (OSError, ValueError, IndexError):
            pass
    return total


def stop_group(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    process.wait()


def supervise(request, config):
    """Run a worker, collect phase events, and enforce time and memory limits."""
    artifact = Path(request['artifact'])
    artifact.mkdir()
    request_path = artifact / 'request.json'
    request_path.write_text(json.dumps(request, indent=2) + '\n')
    result = dict(outcome='error', timings={}, representation={}, search={}, phase='startup',
                  peak_rss_bytes=0, phase_peak_rss_bytes={}, representation_complete=False)
    position, pending = 0, ''
    def consume():
        nonlocal position, pending
        path = artifact / 'events.jsonl'
        if not path.exists():
            return
        with path.open() as stream:
            stream.seek(position)
            pending += stream.read()
            position = stream.tell()
        # A worker may still be writing the last event. Read it next time once
        # its terminating newline is present.
        lines = pending.split('\n')
        pending = lines.pop()
        for line in lines:
            event = json.loads(line)
            stamp = event.pop('monotonic')
            if 'phase' in event:
                event['phase_started_monotonic'] = stamp
            result.update(event)

    with (artifact / 'worker.stdout').open('wb') as output, (artifact / 'worker.stderr').open('wb') as errors:
        start = time.monotonic()
        result['phase_started_monotonic'] = start
        process = subprocess.Popen([sys.executable, str(WORKER), str(request_path)], start_new_session=True,
                                   stdout=output, stderr=errors,
                                   env=dict(os.environ, OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1'))
        limit, samples, last_sample, max_gap = None, 0, None, None
        try:
            while process.poll() is None:
                consume()
                now = time.monotonic()
                if last_sample is not None:
                    max_gap = max(max_gap or 0, now - last_sample)
                last_sample = now
                samples += 1
                rss = tree_rss(process.pid)
                result['peak_rss_bytes'] = max(result['peak_rss_bytes'], rss)
                phase = result['phase']
                peaks = result['phase_peak_rss_bytes']
                peaks[phase] = max(peaks.get(phase, 0), rss)
                if rss > config['memory_mib'] * 1024**2:
                    limit = 'memory_limit'
                elif result.get('decision_monotonic', time.monotonic()) - start >= config['wall_seconds']:
                    limit = 'timeout'
                if limit:
                    stop_group(process)
                    break
                time.sleep(config['sample_seconds'])
            consume()
        except BaseException:
            stop_group(process)
            raise
        elapsed = time.monotonic() - start
        stop_group(process)
    # Also check the final event batch if the worker exited between polls.
    if result.get('decision_monotonic', start) - start >= config['wall_seconds']:
        limit = limit or 'timeout'
    result.update(worker_returncode=process.returncode, supervised_elapsed_seconds=elapsed,
                  total_wall_seconds=result['decision_monotonic'] - start if 'decision_monotonic' in result else elapsed)
    if limit:
        result.update(outcome=limit, total_wall_seconds=elapsed)
    elif process.returncode != 0:
        result['outcome'] = 'error'
    result.update(rss_samples=samples,
                  max_observed_sample_gap_seconds=max_gap)
    if result['phase'] != 'complete':
        result['partial_phase_elapsed_seconds'] = max(0, start + elapsed - result['phase_started_monotonic'])
    return result


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--manifest', type=Path, default=ROOT / 'dataset/manifest.json')
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--resume', action='store_true')
    parser.add_argument('--config', type=Path, help='saved config; explicit CLI flags override saved settings')
    parser.add_argument('--jouko', default=argparse.SUPPRESS)
    parser.add_argument('--kissat', default=argparse.SUPPRESS)
    for name, type_ in [('sample-seconds', float),
                        ('repetitions', int), ('order-seed', int), ('solver-seed', int)]:
        parser.add_argument('--' + name, type=type_, default=argparse.SUPPRESS)
    parser.add_argument('--order', choices=['manifest', 'random'], default=argparse.SUPPRESS)
    parser.add_argument('--constancy', choices=['dependence', 'dnf'], default=argparse.SUPPRESS)
    parser.add_argument('--only', nargs='+', help='case IDs, resolved within the chosen manifest')
    parser.add_argument('--pilot-backend', choices=['sat', 'asp'], help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    args.backends = [args.pilot_backend] if args.pilot_backend else ['sat', 'asp']
    try:
        config = resolve_config(DEFAULTS, args.config, vars(args))
    except ValueError as error:
        parser.error(str(error))
    return parser, args, config


def load_cases(manifest, selected_ids=None):
    """Select inputs and verify their semantics and file hashes before timing."""
    suite = manifest.parent
    document = json.loads(manifest.read_text())
    cases = document['inputs']
    if document['semantics'] != 'lax':
        raise ValueError('The benchmark requires lax semantics')
    if selected_ids:
        missing = set(selected_ids) - {case['id'] for case in cases}
        if missing:
            raise ValueError(f'unknown case IDs: {sorted(missing)}')
        cases = [case for case in cases if case['id'] in selected_ids]
    if not cases or len({case['id'] for case in cases}) != len(cases):
        raise ValueError('The manifest must select at least one input, with no duplicate IDs')
    for case in cases:
        if set(case['files']) != {'formula', 'instance'}:
            raise ValueError('Missing required input files')
        for record in case['files'].values():
            path, expected_hash = record['path'], record['sha256']
            if digest(contained_path(suite, path)) != expected_hash:
                raise ValueError(f'input hash mismatch: {path}')
    return cases


def schedule_jobs(cases, backends, config):
    jobs = [
        job(case['id'], backend, repetition)
        for case in cases
        for repetition in range(1, config['repetitions'] + 1)
        for backend in dict.fromkeys(backends)
    ]
    if config['order'] == 'random':
        random.Random(config['order_seed']).shuffle(jobs)
    return jobs


def run_metadata(manifest, descriptors, jobs, backends, config, clingo_version, out):
    """Record the input plan, tool versions, environment, and measurement boundaries."""
    revision = subprocess.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT, capture_output=True, text=True)
    dirty = subprocess.run(['git', 'status', '--porcelain'], cwd=ROOT, capture_output=True, text=True)
    harness_files = source_files()
    kissat_version = None
    if 'sat' in backends:
        kissat_version = subprocess.check_output([config['kissat'], '--version'], text=True).strip()
    return dict(
        schema_version=PIPELINE_SCHEMA_VERSION,
        experiment='pipeline',
        config=config,
        dataset=dict(path=os.path.relpath(manifest, out), sha256=digest(manifest)),
        started_utc=datetime.now(timezone.utc).isoformat(),
        python=sys.version,
        platform=platform.platform(),
        git_revision=revision.stdout.strip(),
        git_status=dirty.stdout,
        jouko_sha256=digest(config['jouko']),
        kissat_sha256=digest(config['kissat']) if 'sat' in backends else None,
        kissat_version=kissat_version,
        clingo_version=clingo_version,
        solver_threads=1,
        solver_options=dict(sat=list(KISSAT_OPTIONS), asp=list(CLINGO_OPTIONS)),
        hardware=dict(
            logical_cpus=os.cpu_count(),
            machine=platform.machine(),
            processor=platform.processor(),
        ),
        harness_sha256={str(path.relative_to(ROOT)): digest(path) for path in harness_files},
        execution_order=jobs,
        instances=list(descriptors.values()),
        timing_boundary='fresh worker launch to observed decision; post-decision collection separately recorded',
        pipeline_timing_boundary='worker pipeline entry to observed decision; excludes launch/setup and post-decision collection',
        memory_mode='sampled process-tree RSS, approximate enforcement',
        memory_measurement='sampled simultaneous process-group RSS; shared pages counted per process',
        representation_formats=dict(sat='DIMACS CNF', asp='text ASPIF 1.0 observer stream'),
    )


def execute_jobs(jobs, descriptors, suite, out, config):
    """Run jobs in order and save each result before starting the next job."""
    from .resume import completed_jobs, prepare_attempt
    done = completed_jobs(out, jobs, schema_version=PIPELINE_SCHEMA_VERSION)
    with (out / 'results.jsonl').open('a', buffering=1) as results:
        for order, planned in enumerate(jobs, 1):
            if order in done:
                continue
            case_id = planned['instance_id']
            backend = planned['backend']
            repetition = planned['repetition']
            case = descriptors[case_id]
            artifact = out / 'runs' / f'{order:04d}_{case_id}_{backend}_r{repetition}'
            if prepare_attempt(artifact, out, results, planned, order, schema_version=PIPELINE_SCHEMA_VERSION):
                continue
            request = dict(
                config,
                artifact=str(artifact),
                backend=backend,
                semantics='lax',
                formula=str(suite / case['files']['formula']['path']),
                instance=str(suite / case['files']['instance']['path']),
            )
            result = supervise(request, config)
            result.update(
                instance=case,
                backend=backend,
                repetition=repetition,
                execution_index=order,
                artifact=str(artifact.relative_to(out)),
            )
            saved = compact_pipeline_record(result)
            temporary = artifact / 'result.tmp'
            temporary.write_bytes(json_bytes(saved))
            temporary.replace(artifact / 'result.json')
            results.write(json.dumps(saved) + '\n')
            print(f"[{order}/{len(jobs)}] {case_id} {backend} r{repetition}: {result['outcome']} "
                  f"{result['total_wall_seconds']:.3f}s {result['peak_rss_bytes'] / 1024**2:.1f} MiB", flush=True)


def main():
    parser, args, config = parse_args()
    clingo_version = None
    try:
        required_executables = ('jouko', 'kissat') if 'sat' in args.backends else ('jouko',)
        for key in required_executables:
            config[key] = executable(config[key])
        if 'asp' in args.backends:
            import clingo
            clingo_version = clingo.__version__
    except (ValueError, ImportError) as error:
        parser.error(str(error) + '; see README.md benchmark setup')

    manifest = args.manifest.resolve()
    try:
        cases = load_cases(manifest, args.only)
    except ValueError as error:
        parser.error(str(error))
    descriptors = {case['id']: describe(case, manifest.parent) for case in cases}
    jobs = schedule_jobs(cases, args.backends, config)

    out = args.out.resolve()
    if args.resume and out.exists():
        saved = json.loads((out / 'manifest.json').read_text())
        if (saved.get('experiment') != 'pipeline' or saved.get('schema_version') != PIPELINE_SCHEMA_VERSION or
                saved['config'] != config or saved['dataset']['sha256'] != digest(manifest) or saved['execution_order'] != jobs):
            parser.error('Resume settings, inputs, or execution order differ from the saved study')
        for key in required_executables:
            if saved.get(key + '_sha256') != digest(config[key]):
                parser.error(f'Resume executable changed: {key}')
        if saved.get('clingo_version') != clingo_version:
            parser.error('Resume clingo version changed')
        if saved['harness_sha256'] != {str(p.relative_to(ROOT)): digest(p) for p in source_files()}:
            parser.error('Resume harness changed')
        execute_jobs(jobs, descriptors, manifest.parent, out, config)
        return
    out.mkdir(parents=True, exist_ok=False)
    (out / 'runs').mkdir()
    metadata = run_metadata(manifest, descriptors, jobs, args.backends, config, clingo_version, out)
    temporary = out / 'manifest.tmp'
    temporary.write_bytes(json_bytes(metadata))
    temporary.replace(out / 'manifest.json')
    execute_jobs(jobs, descriptors, manifest.parent, out, config)


if __name__ == '__main__':
    main()
