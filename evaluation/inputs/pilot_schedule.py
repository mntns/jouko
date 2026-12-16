"""Choose an input-size range within a fixed search budget."""
import math

from .generators.workloads import PILOT_DEFAULTS
from evaluation.shared.measurements import finite

VERSION = 'bounded-adaptive/2'
SCHEMA_VERSION = 1
LIMITS = dict(wall_seconds=60, memory_mib=4096)
BACKENDS = ('sat', 'asp')


def assess(config, size, seeds, observations):
    rows = [observations.get((config['id'], size, seed, backend))
            for seed in seeds for backend in BACKENDS]
    for row in rows:
        if row is None:
            continue
        completed = row['outcome'] in ('sat', 'unsat')
        if row['outcome'] == 'error' or (completed and not finite(row.get('total_wall_seconds'), True)):
            return 'error'
    if any(row is None for row in rows):
        return 'pending'
    return 'passed' if all(row['outcome'] in ('sat', 'unsat') for row in rows) else 'resource_failure'


def decision(config, seeds, observations, settings=None):
    """Reconstruct the search from observations, then return its next step or result."""
    settings = PILOT_DEFAULTS if settings is None else settings
    size = config['start_size']
    passed = failed = None
    tested = []
    result = dict(status='pending', selected_size=None,
                  failing_size=None, tested_sizes=tested, stop_reason=None)
    while True:
        status = assess(config, size, seeds, observations)
        tested.append(dict(size=size, status=status))
        if status == 'pending':
            return dict(result, next_size=size, next_seeds=list(seeds), phase='search')
        if status == 'error':
            return dict(result, status='error', stop_reason='error')
        if status == 'passed':
            passed = size
        else:
            failed = size
        result.update(selected_size=passed, failing_size=failed)

        if passed == config['max_size']:
            reason = 'maximum_reached'
        elif failed == config['min_size']:
            reason = 'minimum_failed'
        elif passed is not None and failed is not None and failed - passed <= 1:
            reason = 'no_intermediate_size'
        elif passed is not None and failed is not None and (failed - passed) / passed <= settings['relative_tolerance']:
            reason = 'tolerance_reached'
        elif len(tested) >= settings['max_search_sizes']:
            reason = 'budget_exhausted'
        else:
            if passed is not None and failed is not None:
                size = min(failed - 1, max(passed + 1, math.isqrt(passed * failed)))
            elif passed is not None:
                if size >= config['max_size'] / settings['growth_factor']:
                    size = config['max_size']
                else:
                    size = min(config['max_size'], max(size + 1, math.ceil(size * settings['growth_factor'])))
            else:
                size = max(config['min_size'], min(size - 1, math.floor(size / settings['growth_factor'])))
            continue
        break

    result['stop_reason'] = reason
    if passed is None:
        return dict(result, status='no_usable_size')
    return dict(result, status='selected', selected_size=passed)


def summarize(design, seeds, observations):
    rows = []
    for config in design['configurations']:
        row = dict(configuration_id=config['id'], **decision(config, seeds, observations, design['pilot']))
        rows.append(row)
    return dict(schema_version=SCHEMA_VERSION, experiment='pilot', version=VERSION,
                status='incomplete' if any(row['status'] == 'pending' for row in rows) else 'complete',
                design=design, limits=LIMITS, seeds=list(seeds),
                configurations=rows)
