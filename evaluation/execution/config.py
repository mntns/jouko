"""Saved-setting precedence and validation shared by pipeline/replay launchers."""
import json
import math
from evaluation.shared.records import PIPELINE_SCHEMA_VERSION, REPLAY_SCHEMA_VERSION


def resolve_config(defaults, saved_path=None, overrides=None):
    saved = json.loads(saved_path.read_text()) if saved_path else {}
    if not isinstance(saved, dict):
        raise ValueError('Saved config must be a JSON object')
    versions = {'pipeline': PIPELINE_SCHEMA_VERSION, 'solver_replay': REPLAY_SCHEMA_VERSION}
    if saved.get('experiment') in versions and saved.get('schema_version') == versions[saved['experiment']]:
        saved = saved['config']
        if not isinstance(saved, dict):
            raise ValueError('Manifest config must be a JSON object')
    # Older pipeline configs recorded this option; both values used direct encoding.
    if 'constancy' in defaults and saved.get('inclusion') in ('direct', 'graph'):
        del saved['inclusion']
    unknown = set(saved) - set(defaults)
    if unknown:
        raise ValueError(f'unsupported saved settings: {sorted(unknown)}; use settings for this experiment mode')
    config = dict(defaults, **saved)
    config.update({key: value for key, value in (overrides or {}).items() if key in defaults and value is not None})
    if config['wall_seconds'] != 60 or config['memory_mib'] != 4096:
        raise ValueError('Study cutoffs are fixed at 60 seconds / 4096 MiB')
    for key in ('wall_seconds', 'memory_mib', 'sample_seconds', 'repetitions'):
        value = config[key]
        if (not isinstance(value, (int, float)) or isinstance(value, bool) or
                not math.isfinite(value) or value <= 0):
            raise ValueError(f'{key} must be finite and positive')
    for key in ('memory_mib', 'repetitions', 'solver_seed', 'order_seed'):
        if type(config[key]) is not int:
            raise ValueError(f'{key} must be an integer')
    if config['solver_seed'] < 0:
        raise ValueError('solver_seed must be nonnegative')
    for key, allowed in [('order', ('manifest', 'random')),
                         ('constancy', ('dependence', 'dnf'))]:
        if key in config and config[key] not in allowed:
            raise ValueError(f'invalid {key}: {config[key]}')
    return config
