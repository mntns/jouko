"""Analyze saved runs and write result tables and figure descriptions."""

from collections import Counter, defaultdict
from statistics import median
from evaluation.shared.type_names import type_info
from evaluation.shared.measurements import finite, measured_median, repetition_issues, observed_decision, group_decision
from evaluation.shared.common import write_csv
from evaluation.shared.records import normalize_records

BACKENDS = ('sat', 'asp')
PHASES = ('startup_setup', 'encoding', 'cnf_counting', 'loading_preparation',
          'grounding', 'ground_finalization', 'solver_to_decision', 'unattributed')
PHASE_LABELS = ('Worker startup/setup', 'Encoding', 'CNF counting', 'ASP loading/preparation',
                'ASP grounding', 'Ground finalization', 'Solver to decision', 'Unattributed')


def phase_components(run):
    """Disjoint intervals ending at decision, not at solver statistics completion.

    Large accounting discrepancies invalidate the vector; only sub-microsecond
    floating-point discrepancies may be rounded to zero, and remain exported.
    """
    total, pipeline = run.get('total_wall_seconds'), run.get('pipeline_seconds')
    if not finite(total, positive=True) or not finite(pipeline):
        return None, 'missing_or_invalid_total_or_pipeline_interval'
    times = run.get('timings', {})
    components = dict.fromkeys(PHASES, 0.)
    fields = [('encoding', times.get('encoding_seconds'))]
    if run['backend'] == 'sat':
        fields += [('cnf_counting', times.get('representation_count_seconds')),
                   ('solver_to_decision', run.get('solver_decision_seconds'))]
    else:
        fields += [('loading_preparation', times.get('loading_preparation_seconds')),
                   ('grounding', times.get('grounding_seconds')),
                   ('ground_finalization', times.get('ground_representation_seconds')),
                   ('solver_to_decision', times.get('solver_call_seconds'))]
    for key, value in fields:
        if not finite(value):
            return None, f'missing_or_invalid_phase:{key}'
        components[key] = value
    startup = total - pipeline
    remainder = pipeline - sum(components.values())
    tolerance = max(1e-6, total * 1e-8)
    if startup < -tolerance or remainder < -tolerance:
        return None, 'phase_intervals_exceed_total_or_pipeline'
    components['startup_setup'] = max(0., startup)
    components['unattributed'] = max(0., remainder)
    return components, None


def build_analysis(results, manifest=None):
    explicit_instances = bool((manifest or {}).get('instances')) and not (manifest or {}).get('_inferred_instances')
    manifest, results = normalize_records(results, manifest)
    manifest = manifest or {}
    cases = {case['id']: case for case in manifest.get('instances', [])}
    groups, planned = defaultdict(list), defaultdict(set)
    for run in results:
        cases.setdefault(run['instance']['id'], run['instance'])
        groups[run['instance']['id'], run['backend']].append(run)
    for job in manifest.get('execution_order', []):
        if job['backend'] in BACKENDS:
            planned[job['instance_id'], job['backend']].add(job['repetition'])
    fallback_repetitions = manifest.get('config', {}).get('repetitions')
    observed_repetitions = {r['repetition'] for r in results}
    def expected_repetitions(case_id, backend):
        if manifest.get('execution_order') and (case_id, backend) not in planned:
            return set()
        return planned[case_id, backend] or (set(range(1, fallback_repetitions + 1)) if fallback_repetitions else observed_repetitions)
    selected = set(planned) | set(groups)
    if not manifest.get('execution_order') and explicit_instances:
        selected |= {(case_id, backend) for case_id in cases for backend in BACKENDS}
    inputs, phases, issues = [], [], []
    lookup = {}
    for case_id, case in sorted(cases.items()):
        formula_hash = (case.get('files', {}).get('formula', {}).get('sha256')
                        or case.get('sha256', {}).get(case.get('formula_path')))
        domain, width, team = (case.get('actual_domain_size'), case.get('actual_team_width'), case.get('actual_team_size'))
        density = team / domain**width if finite(domain, True) and type(width) is int and width >= 0 and finite(team) else None
        naming = type_info(case)
        all_runs = [r for b in BACKENDS for r in groups[case_id, b]]
        observed = observed_decision(all_runs)
        base = dict(id=case_id, family=naming['type_id'], **naming,
                    expected_result=case['expected_result'], structural_group=case['structural_group'], group_basis=case['group_basis'],
                    eligibility_basis='completed_measurements',
                    observed_decision=observed, decision_label=observed if case['expected_result'] == 'unknown' else case['expected_result'],
                    actual_team_size=team, domain_size=domain, root_width=width, team_density=density,
                     formula_hash=formula_hash, formula_group=formula_hash or f'unknown:{case_id}')
        if density is not None and density > 1:
            issues.append(dict(id=case_id, backend=None, repetition=None, reason='team_density_exceeds_one'))
        for backend in BACKENDS:
            key = case_id, backend
            runs = sorted(groups[key], key=lambda r: (r['repetition'], r.get('execution_index', 0)))
            expected = expected_repetitions(case_id, backend)
            seen = Counter(r['repetition'] for r in runs)
            reasons = repetition_issues(runs, expected)
            if any(r['outcome'] not in ('sat', 'unsat') for r in runs):
                reasons.append('resource_failure_or_error')
            if any(not finite(r.get('total_wall_seconds'), True) for r in runs):
                reasons.append('invalid_total_time')
            eligible = not reasons
            row = dict(base, backend=backend, eligible=eligible, exclusion_reasons=reasons,
                        selected=key in selected, complete=not repetition_issues(runs, expected),
                        missing_runs=len(expected - set(seen)),
                        solved_runs=sum(r['outcome'] in ('sat', 'unsat') for r in runs),
                       planned_repetitions=sorted(expected), observed_repetitions=sorted(seen), runs=len(runs),
                       outcomes=dict(Counter(r['outcome'] for r in runs)),
                       total_median_seconds=median(r['total_wall_seconds'] for r in runs) if eligible else None,
                       encoding_median_seconds=measured_median(r.get('timings', {}).get('encoding_seconds') for r in runs),
                       solver_median_seconds=measured_median(r.get('timings', {}).get('solver_call_seconds') for r in runs) if eligible else None,
                       peak_rss_mib=measured_median(r['peak_rss_bytes'] / 1024**2 for r in runs if finite(r.get('peak_rss_bytes'), True)),
                       solver_phase_tree_rss_mib=measured_median(
                           r.get('phase_peak_rss_bytes', {}).get('solver_call_seconds', 0) / 1024**2
                           for r in runs if finite(r.get('phase_peak_rss_bytes', {}).get('solver_call_seconds'), True)),
                        runtime_samples=[r.get('total_wall_seconds') for r in runs])
            row['observed_decision'] = observed_decision(runs)
            if case['expected_result'] == 'unknown':
                row['decision_label'] = row['observed_decision']
            # Completed representation/phase measurements remain useful even
            # if a later solver stage failed. No partial size is inferred.
            for target, field in [('representation_bytes', 'cnf_bytes' if backend == 'sat' else 'ground_representation_bytes'),
                                  ('representation_atoms', 'variables' if backend == 'sat' else 'ground_atoms'),
                                  ('aggregate_elements', 'aggregate_elements')]:
                row[target] = measured_median(r.get('representation', {}).get(field) for r in runs)
            row['literal_occurrences'] = measured_median(
                r.get('representation', {}).get('literal_occurrences') if backend == 'sat' else
                sum(r['representation'][k] for k in ('head_literal_occurrences', 'body_literal_occurrences'))
                if all(k in r.get('representation', {}) for k in ('head_literal_occurrences', 'body_literal_occurrences')) else None
                for r in runs)
            row['representation_samples'] = sum('variables' in r.get('representation', {}) if backend == 'sat' else
                                                'ground_atoms' in r.get('representation', {}) for r in runs)
            for field in ('clauses', 'facts', 'normal_rules', 'choice_rules', 'constraints', 'weight_rules',
                          'non_ground_source_bytes'):
                row[field] = measured_median(r.get('representation', {}).get(field) for r in runs)
            for field in ('decisions', 'conflicts', 'propagations', 'restarts'):
                row[field] = measured_median(r.get('search', {}).get(field) for r in runs) if eligible else None
            inputs.append(row)
            lookup[key] = row
            if not eligible:
                continue
            target = row['total_median_seconds']
            representative = min(runs, key=lambda r: (abs(r['total_wall_seconds'] - target), r['repetition']))
            components, error = phase_components(representative)
            if error:
                issues.append(dict(id=case_id, backend=backend, repetition=representative['repetition'], reason=error))
            else:
                phases.append(dict(base, backend=backend, repetition=representative['repetition'],
                                   total_seconds=representative['total_wall_seconds'],
                                   selection='nearest median total; ties by repetition',
                                   accounting_residual_seconds=representative['total_wall_seconds'] - sum(components.values()),
                                   **components))
    speedups = []
    for case_id in sorted(cases):
        sat, asp = (lookup[case_id, backend] for backend in BACKENDS)
        reasons = [f'{r["backend"]}:{reason}' for r in (sat, asp) for reason in r['exclusion_reasons']]
        if sat['planned_repetitions'] != asp['planned_repetitions']:
            reasons.append('different_planned_repetitions_between_backends')
        speedups.append(dict(id=case_id, family=sat['family'], **type_info(sat),
                              expected_result=sat['expected_result'], structural_group=sat['structural_group'], group_basis=sat['group_basis'],
                              eligibility_basis=sat['eligibility_basis'], observed_decision=group_decision([sat, asp], 'observed_decision'), decision_label=group_decision([sat, asp]),
                             eligible=not reasons, exclusion_reasons=reasons,
                             sat_median_seconds=sat['total_median_seconds'], asp_median_seconds=asp['total_median_seconds'],
                             speedup=sat['total_median_seconds'] / asp['total_median_seconds'] if not reasons else None))
    return dict(inputs=inputs, comparisons=speedups, phases=phases, issues=issues)


def write_analysis_tables(output, analysis):
    for name in ('inputs', 'comparisons', 'phases'):
        write_csv(output / f'{name}.csv', analysis[name])
    issues = output / 'issues.csv'
    if analysis['issues']:
        write_csv(issues, analysis['issues'])
    elif issues.exists():
        issues.unlink()


def write_visualization_index(output, figures, analysis, plotted):
    eligible = sum(row['eligible'] for row in analysis['comparisons'])
    text = ['# Benchmark figures', '',
            f"Matched eligible inputs: **{eligible}/{len(analysis['comparisons'])}**. "
            f"Phase-accounting issues: **{len(analysis['issues'])}**.", '',
            'Runtime analysis requires every planned repetition to finish with valid measurements. Expected labels and observed outcomes are recorded separately and need not agree.',
            'Excluded inputs and reasons remain in inputs.csv and comparisons.csv; failures are not assigned numeric speedups.',
            'Phase breakdowns use the repetition nearest each input\'s median total time, breaking ties by repetition number. All phases come from that run.',
            'Phase percentage bars average each input\'s phase shares within its family and backend, with equal input weight.',
            'Startup/setup and unattributed time are calculated from the time left outside measured phases. They can include more than OS overhead.',
            'SAT solver-to-decision excludes post-decision statistics. Grounding includes the observer and ASPIF serialization.',
            'Memory is the largest sampled sum of RSS across the worker process group. CNF clauses and ASP rules are different units.',
            'Reporting generates only family_phase_percent.pdf, study_performance.pdf, and study_representation_atoms.pdf.',
            'Raw repetitions remain in the source results.jsonl; density is recorded in inputs.csv.', '',
            'Scatter colors identify families. Each point is one input summarized across repetitions, not an average across configurations or sizes.',
            'SAT/Kissat is on the x-axis; ASP/Clasp is on the y-axis. Diagonals indicate equal numeric values.',
            'Pipeline memory is sampled process-group peak RSS. Isolated solver memory is kernel process-lifetime peak RSS.',
            'Isolated runtime includes process launch, loading, preprocessing, solving, and shutdown; it is not search-only time.',
            'Representation atoms compare CNF variables with observed ASP ground atom IDs, not interchangeable complexity units. Completed representations remain included after later solver failure.', '',
            '## Figures', '']
    if not plotted:
        text.append('Plotting was disabled. Analysis tables were updated.')
    if figures:
        text.extend(['All linked figures include every selected family.', ''])
        text.extend(['| Metric | Figure |', '|---|---|'])
        for figure in figures:
            text.append(f"| {figure['title']} | [{figure['file']}]({figure['file']}) |")
        text.append('')
        text.extend(['', '### Figure details', ''])
        for figure in figures:
            text.append(f"- **{figure['file']}** — {figure['description']} Data: `{figure['data']}`.")
    text.extend(['', '## Supporting tables', ''])
    for name in ('inputs', 'comparisons', 'phases'):
        text.append(f'- [{name}.csv]({name}.csv) — analysis table')
    if (output / 'family_phase_percent.csv').exists():
        text.append('- [family_phase_percent.csv](family_phase_percent.csv) — phase-bar values')
    if analysis['issues']:
        text.append('- [issues.csv](issues.csv) — measurement issues')
    text.append('')
    (output / 'VISUALIZATIONS.md').write_text('\n'.join(text))
