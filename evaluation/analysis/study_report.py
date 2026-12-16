"""Join separately bounded pipeline and replay measurements by input/backend."""
from evaluation.shared.common import digest
from evaluation.shared.records import load_run


def integrate_replay(study, analysis):
    root = study / 'replay'
    if not (root / 'manifest.json').exists():
        return []
    metadata, _ = load_run(root, missing_ok=True)
    for name in ('manifest', 'results'):
        path = study / ('manifest.json' if name == 'manifest' else 'results.jsonl')
        if metadata['source'][f'{name}_sha256'] != digest(path):
            raise ValueError(f'Replay source {name} does not match this study')
    from .replay_analysis import load_analysis
    replay = load_analysis(root)
    backends = {'sat': 'kissat_replay', 'asp': 'clasp_replay'}
    lookup = {(row['id'], row['backend']): row for row in replay['inputs']}
    pairs = {row['id']: row for row in replay['comparisons']}
    fields = {'eligible': 'eligible', 'exclusion_reasons': 'exclusion_reasons',
              'process_median_seconds': 'wall_seconds', 'kernel_peak_rss_mib': 'peak_rss_mib',
              'runs': 'runs', 'outcomes': 'outcomes', 'planned_repetitions': 'planned_repetitions'}
    for row in analysis['inputs']:
        saved = lookup.get((row['id'], backends[row['backend']]))
        for target, source in fields.items():
            row['replay_' + target] = saved.get(source) if saved else None
        row['replay_eligible'] = bool(saved and saved['eligible'])
        if saved is None:
            row['replay_exclusion_reasons'] = ['missing_replay_input']
    for row in analysis['comparisons']:
        saved = pairs.get(row['id'])
        row['replay_eligible'] = bool(saved and saved['eligible'])
        for field in ('speedup', 'exclusion_reasons', 'kissat_wall_seconds', 'clasp_wall_seconds',
                      'kissat_peak_rss_mib', 'clasp_peak_rss_mib'):
            row['replay_' + field] = saved.get(field) if saved else None
        if saved is None:
            row['replay_exclusion_reasons'] = ['missing_replay_pair']
    return []
