"""Pure analysis of isolated solver replay; no plotting or process execution."""
from collections import Counter, defaultdict
from statistics import median
from evaluation.shared.measurements import finite, repetition_issues, observed_decision, group_decision
from evaluation.shared.records import load_run, normalize_case
from evaluation.shared.replay_records import expand_artifacts
from evaluation.shared.type_names import configuration_key, type_info

BACKENDS = ('kissat_replay', 'clasp_replay')


def analyze(results, artifacts, repetitions, execution_order=None):
    runs, planned = defaultdict(list), defaultdict(set)
    for row in results:
        runs[row['instance']['id'], row['backend']].append(row)
    for job in execution_order or []:
        planned[job['instance_id'], job['backend']].add(job['repetition'])
    inputs = []
    for artifact in artifacts:
        case, backend = normalize_case(artifact['instance']), artifact['backend']
        rows = runs[case['id'], backend]
        expected = planned[case['id'], backend] if execution_order else set(range(1, repetitions + 1))
        reasons = []
        if artifact['status'] != 'ready':
            reasons.append(artifact['status'])
        if repetition_issues(rows, expected):
            reasons.append('incomplete_or_duplicate_repetitions')
        if any(r['outcome'] not in ('sat', 'unsat') for r in rows):
            reasons.append('resource_failure_or_error')
        if any(not finite(r.get('wall_seconds'), True) for r in rows):
            reasons.append('invalid_total_time')
        eligible = not reasons
        family, cover = configuration_key(case)
        row = dict(id=case['id'], family=family, **type_info(case), backend=backend,
                   expected_result=case['expected_result'], structural_group=case['structural_group'], group_basis=case['group_basis'],
                   decision_label=observed_decision(rows) if case['expected_result'] == 'unknown' else case['expected_result'],
                   observed_decision=observed_decision(rows), eligibility_basis='completed_measurements',
                   eligible=eligible, exclusion_reasons=reasons, runs=len(rows),
                   planned_repetitions=sorted(expected), observed_repetitions=sorted({r['repetition'] for r in rows}),
                   outcomes=dict(Counter(r['outcome'] for r in rows)),
                   representation_bytes=artifact['canonical']['bytes'] if artifact['canonical'] else None)
        for target, field in [('wall_seconds', 'wall_seconds'), ('peak_rss_mib', 'solver_process_peak_rss_bytes')]:
            values = [r[field] for r in rows if finite(r.get(field), True)]
            row[target] = median(values) / (1024**2 if target == 'peak_rss_mib' else 1) if eligible and len(values) == len(rows) and values else None
        for diagnostic in ('decisions', 'conflicts', 'propagations', 'restarts'):
            values = [r.get('search', {}).get(diagnostic) for r in rows]
            row[diagnostic] = median(values) if eligible and values and all(finite(v) for v in values) else None
        inputs.append(row)
    return inputs


def compare_inputs(inputs):
    lookup = {(row['id'], row['backend']): row for row in inputs}
    comparisons = []
    for identity in sorted({row['id'] for row in inputs}):
        pair = [lookup.get((identity, backend)) for backend in BACKENDS]
        case = next(row for row in pair if row is not None)
        reasons = []
        for backend, row in zip(BACKENDS, pair):
            reasons.extend(f'{backend}:{reason}' for reason in
                           (['missing_backend'] if row is None else row['exclusion_reasons']))
        if all(pair):
            if pair[0].get('planned_repetitions') != pair[1].get('planned_repetitions'):
                reasons.append('different_planned_repetitions_between_backends')
        result = dict(id=identity, family=case['family'], **type_info(case),
                      structural_group=case['structural_group'], group_basis=case['group_basis'],
                      expected_result=case['expected_result'], decision_label=group_decision([row for row in pair if row]),
                      eligible=not reasons, exclusion_reasons=reasons)
        for metric in ('wall_seconds', 'peak_rss_mib'):
            for name, row in zip(('kissat', 'clasp'), pair):
                result[f'{name}_{metric}'] = row[metric] if row and not reasons else None
        result['speedup'] = result['kissat_wall_seconds'] / result['clasp_wall_seconds'] if not reasons else None
        comparisons.append(result)
    return comparisons


def build_analysis(results, artifacts, manifest):
    inputs = analyze(results, artifacts, manifest['config']['repetitions'], manifest.get('execution_order'))
    return dict(inputs=inputs, comparisons=compare_inputs(inputs))


def load_analysis(root):
    """Load replay measurements for joining, without exporting separate tables."""
    metadata, results = load_run(root, missing_ok=True)
    if metadata.get('experiment') != 'solver_replay':
        raise ValueError('expected a solver-replay directory, not pipeline measurements')
    artifacts = expand_artifacts(metadata['artifacts'], metadata['instances'])
    return build_analysis(results, artifacts, metadata)
