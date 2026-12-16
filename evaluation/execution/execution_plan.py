"""Define and validate jobs for pipeline, replay, and pilot runs."""

BACKENDS = ('sat', 'asp', 'kissat_replay', 'clasp_replay')


def job(instance_id, backend, repetition):
    if not isinstance(instance_id, str) or not instance_id:
        raise ValueError('Execution-plan instance_id must be a nonempty string')
    if backend not in BACKENDS:
        raise ValueError(f'Unknown execution-plan backend: {backend}')
    if type(repetition) is not int or repetition < 1:
        raise ValueError('Execution-plan repetition must be a positive integer')
    return dict(instance_id=instance_id, backend=backend, repetition=repetition)


def normalize_plan(entries):
    """Validate named execution jobs and reject duplicates."""
    result, seen = [], set()
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {'instance_id', 'backend', 'repetition'}:
            raise ValueError(f'Invalid execution-plan entry: {entry!r}')
        normalized = job(**entry)
        identity = normalized['instance_id'], normalized['backend'], normalized['repetition']
        if identity in seen:
            raise ValueError(f'Duplicate execution-plan job: {identity}')
        seen.add(identity)
        result.append(normalized)
    return result
