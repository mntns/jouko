"""Compact pipeline records; derive analysis descriptors only when loading."""
import json
from pathlib import Path
from .common import read_jsonl, digest
from .type_names import type_info
from evaluation.execution.execution_plan import normalize_plan

PIPELINE_SCHEMA_VERSION = 3
REPLAY_SCHEMA_VERSION = 4


def compact_case(case):
    """Keep measured-study input identity, not display or generation metadata."""
    from evaluation.inputs.generate import compact_parameters
    fields = ('id', 'family', 'configuration_id', 'size', 'seed', 'expected_result',
              'actual_team_size', 'actual_team_width', 'actual_domain_size')
    result = {key: case[key] for key in fields if key in case and case[key] is not None}
    if 'parameters' in case:
        result['parameters'] = compact_parameters(case['family'], case['parameters'])
    if 'files' in case:
        result['files'] = case['files']
    if case.get('structural_group', case['id']) != case['id'] or case.get('group_basis', 'input') != 'input':
        result.update(structural_group=case.get('structural_group', case['id']),
                      group_basis=case.get('group_basis', 'input'))
    return result


PIPELINE_FIELDS = (
    'instance_id', 'backend', 'repetition', 'execution_index', 'artifact', 'outcome',
    'phase', 'returncode', 'worker_returncode', 'error', 'limit_phase',
    'termination_signal', 'total_wall_seconds', 'pipeline_seconds',
    'supervised_elapsed_seconds', 'solver_decision_seconds', 'timings',
    'partial_phase_elapsed_seconds', 'peak_rss_bytes', 'phase_peak_rss_bytes',
    'rss_samples', 'max_observed_sample_gap_seconds', 'representation',
    'representation_complete', 'search',
)


def compact_pipeline_record(row):
    """Persist measured intervals and completion, not runtime event bookkeeping."""
    identity = row['instance']['id'] if 'instance' in row else row['instance_id']
    if row.get('instance_id', identity) != identity:
        raise ValueError('Conflicting result instance IDs')
    if type(row.get('representation_complete')) is not bool:
        raise ValueError('Pipeline records require explicit representation_complete')
    result = dict({key: row[key] for key in PIPELINE_FIELDS if key in row},
                  schema_version=PIPELINE_SCHEMA_VERSION, instance_id=identity)
    if 'representation' in result:
        result['representation'] = {k: v for k, v in result['representation'].items() if k != 'ground_bytes_format'}
    return result


def normalize_case(case, metadata=None):
    result = dict(case)
    metadata = dict(case.get('provenance', {}), **(metadata or {}))
    if 'family' in case:
        result.update(type_info(case))
        result['family'] = result['type_id']
    explicit = case.get('structural_group', metadata.get('structural_group'))
    declared_basis = case.get('group_basis', metadata.get('group_basis'))
    result['structural_group'] = explicit or case['id']
    result['group_basis'] = declared_basis or 'input'
    result['provenance'] = dict(case.get('provenance', {}))
    for actual, source in [('actual_team_size', 'team_rows'), ('actual_team_width', 'team_width'),
                           ('actual_domain_size', 'domain_size')]:
        if actual not in result and source in result:
            result[actual] = result[source]
    return result


REPLAY_FIELDS = (
    'instance_id', 'backend', 'repetition', 'execution_index', 'artifact', 'outcome',
    'phase', 'limit_phase', 'returncode', 'termination_signal', 'error',
    'wall_seconds', 'user_cpu_seconds', 'system_cpu_seconds',
    'solver_process_peak_rss_bytes', 'sampled_peak_rss_bytes', 'rss_samples',
    'max_observed_sample_gap_seconds', 'search',
)


def compact_replay_record(row):
    identity = row['instance']['id'] if 'instance' in row else row['instance_id']
    if row.get('instance_id', identity) != identity:
        raise ValueError('Conflicting result instance IDs')
    return dict({key: row[key] for key in REPLAY_FIELDS if key in row},
                schema_version=REPLAY_SCHEMA_VERSION, instance_id=identity)


def normalize_records(rows, manifest=None):
    manifest = dict(manifest or {})
    if 'execution_order' in manifest:
        manifest['execution_order'] = normalize_plan(manifest['execution_order'])
    if 'instances' not in manifest:
        manifest['_inferred_instances'] = True
    if type(manifest.get('schema_version', PIPELINE_SCHEMA_VERSION)) is not int or manifest.get('schema_version', PIPELINE_SCHEMA_VERSION) not in (REPLAY_SCHEMA_VERSION, PIPELINE_SCHEMA_VERSION):
        raise ValueError(f'Unsupported run manifest schema: {manifest["schema_version"]}')
    cases = {}
    for case in manifest.get('instances', []):
        if case['id'] in cases:
            raise ValueError(f'Duplicate manifest instance ID: {case["id"]}')
        cases[case['id']] = normalize_case(case)
    for row in rows:
        version = row.get('schema_version')
        if version is not None and (type(version) is not int or version not in (REPLAY_SCHEMA_VERSION, PIPELINE_SCHEMA_VERSION)):
            raise ValueError(f'Unsupported result schema: {version}')
        if version is not None and 'instance_id' not in row:
            raise ValueError('Persisted records require instance_id')
        if 'instance' not in row:
            continue
        case = normalize_case(row['instance'])
        identity = case['id']
        if row.get('instance_id', identity) != identity:
            raise ValueError('Conflicting result instance IDs')
        if identity in cases:
            previous = cases[identity]
            for key in ('family', 'expected_result', 'parameters', 'sha256', 'structural_group'):
                if key in previous and key in case and previous[key] != case[key]:
                    raise ValueError(f'Conflicting descriptor for {identity}: {key}')
            cases[identity] = dict(previous, **case)
        else:
            cases[identity] = case
    resolved = []
    for row in rows:
        identity = row.get('instance_id', row.get('instance', {}).get('id'))
        if identity not in cases:
            raise ValueError(f'Unknown result instance_id: {identity}')
        resolved.append(dict(row, instance_id=identity, instance=cases[identity]))
    manifest['instances'] = list(cases.values())
    return manifest, resolved


def replay_source(directory, manifest):
    """Resolve current source location and check both immutable source identities."""
    source = (Path(directory) / manifest['source']['path']).resolve()
    for name in ('manifest', 'results'):
        path = source / ('manifest.json' if name == 'manifest' else 'results.jsonl')
        if digest(path) != manifest['source'][f'{name}_sha256']:
            raise ValueError(f'Replay source {name} does not match this study')
    metadata = json.loads((source / 'manifest.json').read_text())
    if metadata.get('experiment') != 'pipeline' or metadata.get('schema_version') != PIPELINE_SCHEMA_VERSION:
        raise ValueError('Replay source must be a current pipeline study')
    return source, metadata


def load_run(directory, filename='results.jsonl', *, missing_ok=False):
    root = Path(directory)
    path = root / 'manifest.json'
    if not path.exists() and (root / 'run_manifest.json').exists():
        raise ValueError('Retired split run manifests are not supported')
    manifest = json.loads(path.read_text())
    experiment = manifest.get('experiment')
    expected = {'pipeline': PIPELINE_SCHEMA_VERSION, 'solver_replay': REPLAY_SCHEMA_VERSION}.get(experiment)
    if expected is None or type(manifest.get('schema_version')) is not int or manifest['schema_version'] != expected:
        raise ValueError(f'Expected {experiment} manifest schema {expected}')
    if experiment == 'solver_replay' and 'instances' not in manifest:
        _, parent = replay_source(root, manifest)
        selected = {a['instance_id'] for a in manifest['artifacts']}
        manifest['instances'] = [case for case in parent['instances'] if case['id'] in selected]
    result_path = root / filename
    rows = [] if missing_ok and not result_path.exists() else read_jsonl(result_path)
    if any(type(row.get('schema_version')) is not int or row['schema_version'] != expected or 'instance' in row for row in rows):
        raise ValueError(f'Expected compact schema-{expected} result records')
    if experiment == 'pipeline' and any(type(row.get('representation_complete')) is not bool for row in rows):
        raise ValueError('Pipeline records require explicit representation_complete')
    if experiment == 'solver_replay':
        from .replay_records import expand_artifacts
        artifacts = expand_artifacts(manifest['artifacts'], manifest['instances'])
        ready = {(a['instance_id'], a['backend']) for a in artifacts if a['status'] == 'ready'}
        if any((row['instance_id'], row['backend']) not in ready for row in rows + manifest.get('execution_order', [])):
            raise ValueError('Replay results/plan reference an ineligible representation')
    return normalize_records(rows, manifest)
