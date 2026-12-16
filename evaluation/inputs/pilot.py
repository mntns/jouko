#!/usr/bin/env python3
"""Test input sizes with three seeds per backend and limits of 60 s / 4096 MiB."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

from .generate import load_design, export_cases
from .generators.workloads import PILOT_SEEDS, make_case, validate_source_bounds
from evaluation.shared.common import digest, json_bytes
from .pilot_schedule import VERSION, SCHEMA_VERSION, LIMITS, BACKENDS, decision, summarize
from evaluation.shared.records import load_run

from evaluation import ROOT, command, source_files


def run_job(config, size, seed, backend, out, source, jouko):
    """Run and save one job, or load its completed result when resuming."""
    suite = out / 'inputs' / f'{config["id"]}_n{size}_s{seed}'
    if not suite.exists():
        export_cases([make_case(config, size, seed, source)], suite)
    destination = out / 'runs' / f'{config["id"]}_n{size}_s{seed}_{backend}'
    if not destination.exists():
        invocation = command(sys.executable, 'benchmark', '--manifest', str(suite / 'manifest.json'),
                   '--jouko', jouko, '--out', str(destination), '--pilot-backend', backend,
                   '--repetitions', '1', '--order', 'manifest')
        subprocess.run(invocation, check=True)
    manifest, rows = load_run(destination)
    if len(rows) != 1 or rows[0]['backend'] != backend or rows[0]['repetition'] != 1:
        raise ValueError(f'Unfinished or unexpected job: {destination}. Move it aside before resuming.')
    row = rows[0]
    expected = json.loads((suite / 'manifest.json').read_text())['inputs'][0]['id']
    if row['instance']['id'] != expected or manifest['jouko_sha256'] != digest(jouko):
        raise ValueError(f'Incompatible saved job: {destination}')
    return dict(configuration_id=config['id'], size=size, seed=seed, backend=backend,
                outcome=row['outcome'], total_wall_seconds=row.get('total_wall_seconds'),
                peak_rss_bytes=row.get('peak_rss_bytes'), artifact=str(destination.relative_to(out)))


def screen(design, seeds, observations, execute, persist):
    """Run missing pilot jobs using the supplied execution and save callbacks."""
    for config in design['configurations']:
        while True:
            step = decision(config, seeds, observations, design['pilot'])
            if step['status'] != 'pending':
                break
            size = step['next_size']
            # Save one run at a time so errors stop the configuration immediately
            # and an interruption can resume at the next missing observation.
            seed, backend = next(
                (seed, backend) for seed in step['next_seeds'] for backend in BACKENDS
                if (config['id'], size, seed, backend) not in observations
            )
            row = execute(config, size, seed, backend)
            if row['outcome'] not in ('sat', 'unsat', 'timeout', 'memory_limit', 'error'):
                raise ValueError('Unexpected pilot outcome')
            row['phase'] = step['phase']
            observations[config['id'], size, seed, backend] = row
            persist(row, summarize(design, seeds, observations))
    return summarize(design, seeds, observations)


def read_observations(path, design, seeds):
    configurations = {c['id']: c for c in design['configurations']}
    observations = {}
    for line in Path(path).read_text().splitlines():
        row = json.loads(line)
        key = row['configuration_id'], row['size'], row['seed'], row['backend']
        config = configurations.get(key[0])
        if (key in observations or config is None or type(key[1]) is not int or
                key[2] not in seeds or key[3] not in BACKENDS or
                row['outcome'] not in ('sat', 'unsat', 'timeout', 'memory_limit', 'error')):
            raise ValueError('Invalid or duplicate saved pilot observation')
        step = decision(config, seeds, observations, design['pilot'])
        if (step['status'] != 'pending' or key[1] != step['next_size'] or
                key[2] not in step['next_seeds'] or row.get('phase') != step['phase']):
            raise ValueError('Saved observation does not match the adaptive pilot schedule')
        observations[key] = row
    return observations


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--design', type=Path, help='JSON design file (default: built-in design)')
    parser.add_argument('--source', type=Path, default=ROOT / 'source/uniprot.csv')
    parser.add_argument('--out', type=Path, required=True, help='Directory for pilot inputs and results')
    parser.add_argument('--jouko', help='Jouko executable (required unless --dry-run)')
    parser.add_argument('--resume', action='store_true', help='Reuse completed runs in --out with the same settings')
    parser.add_argument('--dry-run', action='store_true', help='Describe the pilot without generating inputs or running solvers')
    args = parser.parse_args()
    try:
        design = load_design(args.design)
        validate_source_bounds(design, args.source)
        if args.dry_run:
            runs_per_configuration = design['pilot']['max_search_sizes'] * len(PILOT_SEEDS) * len(BACKENDS)
            print(json.dumps(dict(version=VERSION, design=design, limits=LIMITS, seeds=PILOT_SEEDS,
                maximum_runs_per_configuration=runs_per_configuration,
                maximum_runs=len(design['configurations']) * runs_per_configuration,
                scheduling='Grow or shrink to find passing and failing sizes, refine, then select the largest passing size'), indent=2))
            return
        jouko = shutil.which(args.jouko or '')
        if not jouko:
            raise ValueError('--jouko must name an executable')
        jouko = str(Path(jouko).resolve())
        source_hash = digest(args.source) if any(c['family'] == 'uniprot_fd_cover' for c in design['configurations']) else None
        code_hashes = {str(p.relative_to(ROOT)): digest(p) for p in source_files()}
        identity = dict(schema_version=SCHEMA_VERSION, experiment='pilot',
                        version=VERSION, design=design, seeds=list(PILOT_SEEDS),
                        limits=LIMITS, source_sha256=source_hash,
                        jouko_sha256=digest(jouko), code_sha256=code_hashes)
        out = args.out.resolve()
        observations = {}
        if args.resume:
            saved = json.loads((out / 'manifest.json').read_text())
            if (saved.get('version') != VERSION or
                    type(saved.get('schema_version')) is not int or saved['schema_version'] != SCHEMA_VERSION):
                raise ValueError('Cannot resume this pilot format with the search-only scheduler; use its completed manifest for generation or start a new pilot directory')
            if {k: v for k, v in saved.items() if k not in ('status', 'configurations')} != identity:
                raise ValueError('Resume requires identical design, source, executable, and harness')
            observations = read_observations(out / 'observations.jsonl', design, PILOT_SEEDS)
        else:
            out.mkdir(parents=True, exist_ok=False)
            (out / 'runs').mkdir()
        def write_manifest(summary):
            temporary = out / 'manifest.tmp'
            temporary.write_bytes(json_bytes(dict(identity, **summary)))
            temporary.replace(out / 'manifest.json')
        write_manifest(summarize(design, PILOT_SEEDS, observations))
        with (out / 'observations.jsonl').open('a' if args.resume else 'x', buffering=1) as stream:
            def persist(row, summary):
                stream.write(json.dumps(row) + '\n')
                write_manifest(summary)
            summary = screen(design, PILOT_SEEDS, observations,
                lambda c, n, s, b: run_job(c, n, s, b, out, args.source, jouko), persist)
        write_manifest(summary)
        print(json.dumps(summary['configurations'], indent=2))
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as error:
        parser.error(str(error))


if __name__ == '__main__':
    main()
