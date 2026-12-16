#!/usr/bin/env python3
"""Benchmark fresh solvers on retained Jouko CNF and grounded ASPIF."""

import argparse
from collections import defaultdict
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import random
import shutil
import subprocess
import sys

from .replay_process import (build_helper, execute_solver, parse_solver_result, BUILD_OPTIONS,
                             MEMORY_MEASUREMENT, MEMORY_LIMIT_ENFORCEMENT)
from .solvers import replay_command
from evaluation.shared.common import digest, json_bytes
from .config import resolve_config
from evaluation.shared.records import REPLAY_SCHEMA_VERSION, compact_replay_record, compact_case, load_run, normalize_records
from evaluation.shared.replay_records import canonical_candidate, validate_inventory
from .execution_plan import job
from .environment import development_python, check_dependencies

from evaluation import ROOT, source_files
DEFAULTS = dict(wall_seconds=60., memory_mib=4096, sample_seconds=.001,
                repetitions=3, order_seed=2026, solver_seed=0, kissat='kissat', clingo='clingo')


def contained(root, relative):
    path = (root / relative).resolve()
    if not path.is_relative_to(root.resolve()):
        raise ValueError(f'path escapes source run: {relative}')
    return path


def aspif_complete(path):
    with path.open('rb') as stream:
        if not stream.readline().startswith(b'asp 1 0 0'):
            return False
        stream.seek(max(0, path.stat().st_size - 256))
        return stream.read().rstrip().splitlines()[-1:] == [b'0']


def select_artifacts(source, source_manifest, source_results, only=None):
    """All repeated completed artifacts must agree; no size predictions used."""
    source_manifest, source_results = normalize_records(source_results, source_manifest)
    cases = {case['id']: case for case in source_manifest.get('instances', [])}
    runs = defaultdict(list)
    for run in source_results:
        cases.setdefault(run['instance']['id'], run['instance'])
        runs[run['instance']['id'], run['backend']].append(run)
    if only:
        missing = set(only) - set(cases)
        if missing:
            raise ValueError(f'unknown source IDs: {sorted(missing)}')
        cases = {key: value for key, value in cases.items() if key in only}
    if not cases:
        raise ValueError('source contains no selected instances')
    records = []
    for case_id in sorted(cases):
        for original, backend, name in [('sat', 'kissat_replay', 'encoding.cnf'), ('asp', 'clasp_replay', 'ground.aspif')]:
            candidates, incomplete = [], []
            for run in sorted(runs[case_id, original], key=lambda r: (r['repetition'], r['execution_index'])):
                relative = str(Path(run['artifact']) / name)
                path = contained(source, relative)
                entry = dict(path=relative, source_repetition=run['repetition'],
                             source_execution_index=run['execution_index'])
                if type(run.get('representation_complete')) is not bool:
                    raise ValueError('Source pipeline record requires explicit representation_complete')
                reason = ('generation_incomplete' if not run['representation_complete'] else
                          'missing_file' if not path.is_file() else
                          'aspif_incomplete' if original == 'asp' and not aspif_complete(path) else None)
                if reason:
                    incomplete.append(dict(entry, reason=reason))
                    continue
                candidates.append(dict(entry, sha256=digest(path), bytes=path.stat().st_size))
            hashes = {candidate['sha256'] for candidate in candidates}
            status = 'unavailable' if not candidates else 'artifact_hash_disagreement' if len(hashes) > 1 else 'ready'
            record = dict(instance_id=case_id, backend=backend, status=status,
                          candidates=candidates, incomplete_artifacts=incomplete)
            if status == 'ready':
                record['canonical_repetition'] = candidates[0]['source_repetition']
            records.append(record)
    validate_inventory(records)
    return records


def run_one(record, artifact, config, source):
    canonical = canonical_candidate(record)
    path = contained(source, canonical['path'])
    # Detect accidental changes; checks and JSON bookkeeping are outside timing.
    if digest(path) != canonical['sha256']:
        raise ValueError(f'source representation changed: {path}')
    backend = record['backend']
    command = replay_command(backend, config['kissat' if backend == 'kissat_replay' else 'clingo'], path, config['solver_seed'])
    result = parse_solver_result(execute_solver(command, artifact, config), backend, artifact)
    result.update(instance_id=record['instance_id'], backend=backend)
    return result


def adopt_replay(study, source, source_manifest, *, dry_run=False):
    """Validate and integrate existing measurements without executing any tools."""
    metadata = json.loads((source / 'manifest.json').read_text())
    if metadata.get('experiment') != 'solver_replay':
        raise ValueError('Expected solver replay measurements')
    for key, filename in (('manifest_sha256', 'manifest.json'), ('results_sha256', 'results.jsonl')):
        if metadata['source'][key] != digest(study / filename):
            raise ValueError('Replay provenance does not match this study')
    destination = study / 'replay'
    if destination.exists():
        raise ValueError('Study already contains replay measurements')
    loaded, _ = load_run(source)
    cases = {case['id']: compact_case(case) for case in source_manifest['instances']}
    if any(cases.get(case['id']) != compact_case(case) for case in loaded['instances']):
        raise ValueError('Replay input descriptors differ from the source study')
    if dry_run:
        print(json.dumps(dict(mode='adopt', source=str(source), output=str(destination)), indent=2))
        return
    metadata.pop('instances', None)
    metadata['source']['path'] = '..'
    temporary = source / 'manifest.adopt.tmp'
    with temporary.open('xb') as stream:
        stream.write(json_bytes(metadata))
    try:
        source.rename(destination)
    except BaseException:
        temporary.unlink()
        raise
    try:
        (destination / temporary.name).replace(destination / 'manifest.json')
    except BaseException:
        destination.rename(source)
        temporary.unlink()
        raise
    print(f'Moved replay measurements to {destination}; measurement identities are unchanged.')


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('study', type=Path, help='Pipeline study containing retained CNF/ASPIF')
    parser.add_argument('--out', type=Path, help='Standalone output (default: STUDY/replay)')
    parser.add_argument('--resume', action='store_true', help='Resume standalone output; study replay resumes automatically')
    parser.add_argument('--adopt-replay', type=Path, help='Move existing replay into STUDY/replay without running solvers')
    parser.add_argument('--config', type=Path, help='replay manifest or settings object (not pipeline settings)')
    parser.add_argument('--only', nargs='+')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true', help='Describe replay or adoption without executing tools or writing files')
    mode.add_argument('--check', action='store_true', help='Check replay dependencies only')
    for flag, kind in [('sample-seconds', float),
                       ('repetitions', int), ('order-seed', int), ('solver-seed', int), ('kissat', str), ('clingo', str)]:
        parser.add_argument('--' + flag, type=kind, default=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.adopt_replay and (args.out or args.resume or args.config or args.only or args.check or
                              any(key in vars(args) for key in
                                  ('sample_seconds', 'repetitions', 'order_seed', 'solver_seed', 'kissat', 'clingo'))):
        parser.error('--adopt-replay cannot be combined with execution settings, --out, --resume, or --check')
    return parser, args


def main(argv=None):
    parser, args = parse_args(argv)
    source = args.study.resolve()
    source_manifest, source_results = load_run(source)
    if source_manifest.get('experiment') != 'pipeline':
        parser.error('Replay requires a pipeline source study')
    if args.adopt_replay:
        try:
            adopt_replay(source, args.adopt_replay.resolve(), source_manifest, dry_run=args.dry_run)
        except (OSError, ValueError, KeyError) as error:
            parser.error(str(error))
        return 0
    out = args.out.resolve() if args.out else source / 'replay'
    integrated = out == source / 'replay'
    resuming = out.exists() and (args.resume or integrated)
    if out.exists() and not resuming and not (args.dry_run or args.check):
        parser.error('Replay output already exists; use --resume or a new --out')
    defaults = dict(DEFAULTS)
    parent_config = source_manifest['config']
    for key in ('repetitions', 'solver_seed', 'kissat'):
        defaults[key] = parent_config[key]
    defaults['order_seed'] = parent_config['order_seed'] + 1
    if integrated and not args.check:
        from .resume import completed_jobs
        jobs = source_manifest['execution_order']
        if len(completed_jobs(source, jobs, schema_version=source_manifest['schema_version'], repair=False)) != len(jobs):
            parser.error('Pipeline stage is incomplete; resume it before replay')
    if resuming:
        saved_metadata = json.loads((out / 'manifest.json').read_text())
        if (saved_metadata.get('experiment') != 'solver_replay' or
                type(saved_metadata.get('schema_version')) is not int or saved_metadata['schema_version'] != REPLAY_SCHEMA_VERSION):
            parser.error('Replay storage schema changed; use a new experiment')
        if not args.config:
            args.config = out / 'manifest.json'
        if args.only is None:
            args.only = sorted({entry['instance_id'] for entry in saved_metadata['artifacts']})
    try:
        config = resolve_config(defaults, args.config, vars(args))
    except ValueError as error:
        parser.error(str(error))
    if integrated and any(config[key] != parent_config[key] for key in ('repetitions', 'solver_seed')):
        parser.error('Study replay requires the pipeline repetition count and solver seed; use --out for an independent experiment')
    if not args.dry_run:
        python = development_python(parser, 'replay', argv)
        check_dependencies(parser, config, python)
    for key in (() if args.dry_run else ('kissat', 'clingo')):
        resolved = shutil.which(config[key])
        if not resolved:
            parser.error(f'missing executable: {config[key]}')
        config[key] = str(Path(resolved).resolve())
    if integrated and not args.dry_run:
        if digest(config['kissat']) != source_manifest['kissat_sha256']:
            parser.error('Kissat executable differs from the pipeline executable')
        version = subprocess.check_output([config['clingo'], '--version'], text=True).splitlines()[0].split()[-1]
        if version != source_manifest['clingo_version']:
            parser.error('Clingo replay version differs from the pipeline Python API version')
    if args.check:
        print(f'Replay environment ready ({python}).')
        return 0
    try:
        records = select_artifacts(source, source_manifest, source_results, args.only)
    except ValueError as error:
        parser.error(str(error))
    ready = [record for record in records if record['status'] == 'ready']
    if args.dry_run:
        print(json.dumps(dict(mode='replay', source=str(source), output=str(out),
                              integrated=integrated, resume=resuming,
                              inputs=len({r['instance_id'] for r in records}),
                              available_representations=len(ready),
                              unavailable_representations=sum(r['status'] == 'unavailable' for r in records),
                              timed_runs=len(ready) * config['repetitions'],
                              repetitions=config['repetitions'], order_seed=config['order_seed'],
                              solver_seed=config['solver_seed'],
                              limits={key: config[key] for key in ('wall_seconds', 'memory_mib')},
                              artifact_issues=[dict(instance_id=r['instance_id'], backend=r['backend'], status=r['status'])
                                               for r in records if r['status'] not in ('ready', 'unavailable')]), indent=2))
        return 0
    by_input = {(record['instance_id'], record['backend']): record for record in ready}
    jobs = [job(record['instance_id'], record['backend'], repetition)
            for record in ready for repetition in range(1, config['repetitions'] + 1)]
    random.Random(config['order_seed']).shuffle(jobs)
    source_identity = dict(path=os.path.relpath(source, out),
                           manifest_sha256=digest(source / 'manifest.json'),
                           results_sha256=digest(source / 'results.jsonl'))
    code_hashes = {str(path.relative_to(ROOT)): digest(path) for path in source_files()}
    if resuming:
        if (saved_metadata['config'] != config or
                any(saved_metadata['source'][key] != source_identity[key] for key in ('manifest_sha256', 'results_sha256'))):
            parser.error('Replay resume settings or source measurements changed')
        for key in ('kissat', 'clingo'):
            if saved_metadata['executable_sha256'][key] != digest(config[key]):
                parser.error(f'Replay executable changed: {key}')
        if saved_metadata['harness_sha256'] != code_hashes:
            parser.error('Replay harness changed')
        if saved_metadata['artifacts'] != records:
            parser.error('Replay artifact inventory or selection changed')
        if saved_metadata['execution_order'] != jobs:
            parser.error('Replay execution plan changed')
        if integrated != ('instances' not in saved_metadata):
            parser.error('Replay integrated/standalone scope changed')
        helper = str(out / 'replay-exec')
        if Path(helper).exists():
            if digest(helper) != saved_metadata['native_helper_sha256']:
                parser.error('Replay native helper changed')
        else:
            # Completed experiments may prune the build product, but unfinished
            # measurements must still use the exact helper recorded at setup.
            from .resume import completed_jobs
            done = completed_jobs(out, jobs, schema_version=REPLAY_SCHEMA_VERSION, repair=False)
            if len(done) != len(jobs):
                parser.error('Replay native helper missing from unfinished experiment')
        metadata = saved_metadata
        if metadata['source']['path'] != source_identity['path']:
            metadata['source']['path'] = source_identity['path']
            temporary = out / 'manifest.tmp'
            temporary.write_bytes(json_bytes(metadata))
            temporary.replace(out / 'manifest.json')
    else:
        out.mkdir(parents=True, exist_ok=False)
        (out / 'runs').mkdir()
        # Compilation and identity probes are outside every measured solver process.
        helper = build_helper(out)
        metadata = dict(experiment='solver_replay', schema_version=REPLAY_SCHEMA_VERSION, started_utc=datetime.now(timezone.utc).isoformat(),
                    source=source_identity, artifacts=records, config=config, platform=platform.platform(),
                    python=sys.version, solver_threads=1,
                    versions={k: subprocess.check_output([config[k], '--version'], text=True) for k in ('kissat', 'clingo')},
                    executable_sha256={k: digest(config[k]) for k in ('kissat', 'clingo')},
                    harness_sha256=code_hashes,
                    native_helper_sha256=digest(helper), native_build_options=list(BUILD_OPTIONS),
                    native_compiler=subprocess.check_output(['cc', '--version'], text=True),
                    hardware=dict(logical_cpus=os.cpu_count(), machine=platform.machine()),
                    execution_order=jobs,
                    measurement='launch through observed process completion; Linux wait4 process peak RSS; includes loading and shutdown',
                    memory_limits='sampled process RSS enforcement; no exact kernel ceiling; solvers must not fork',
                    memory_measurement=MEMORY_MEASUREMENT, memory_limit_enforcement=MEMORY_LIMIT_ENFORCEMENT,
                    solver_options={backend: [option for option in replay_command(backend, '', '', config['solver_seed'])[1:-1]
                                              if not option.startswith('--seed=')]
                                    for backend in ('kissat_replay', 'clasp_replay')})
        if not integrated:
            selected = {r['instance_id'] for r in records}
            metadata['instances'] = [compact_case(case) for case in source_manifest['instances'] if case['id'] in selected]
        temporary = out / 'manifest.tmp'
        temporary.write_bytes(json_bytes(metadata))
        temporary.replace(out / 'manifest.json')
    runtime_config = dict(config, helper=helper)
    from .resume import completed_jobs, prepare_attempt
    done = completed_jobs(out, jobs, schema_version=REPLAY_SCHEMA_VERSION)
    with (out / 'results.jsonl').open('a', buffering=1) as stream:
        for index, planned in enumerate(jobs, 1):
            if index in done:
                continue
            record = by_input[planned['instance_id'], planned['backend']]
            repetition = planned['repetition']
            artifact = out / 'runs' / f'{index:04d}_{record["instance_id"]}_{record["backend"]}_r{repetition}'
            if prepare_attempt(artifact, out, stream, planned, index, schema_version=REPLAY_SCHEMA_VERSION):
                continue
            result = run_one(record, artifact, runtime_config, source)
            result.update(repetition=repetition, execution_index=index, artifact=str(artifact.relative_to(out)))
            saved = compact_replay_record(result)
            temporary = artifact / 'result.tmp'
            temporary.write_bytes(json_bytes(saved))
            temporary.replace(artifact / 'result.json')
            stream.write(json.dumps(saved) + '\n')
            print(f'[{index}/{len(jobs)}] {record["instance_id"]} {record["backend"]} r{repetition}: '
                  f'{result["outcome"]} {result["wall_seconds"]:.4f}s {result["solver_process_peak_rss_bytes"] / 1024**2 if result["solver_process_peak_rss_bytes"] is not None else 0:.2f} MiB', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
