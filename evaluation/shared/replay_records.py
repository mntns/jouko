"""Replay inventory invariants and derived in-memory artifact descriptors."""
from pathlib import PurePosixPath
import re

BACKENDS = ('kissat_replay', 'clasp_replay')


def canonical_candidate(record):
    if record['status'] != 'ready':
        return None
    matches = [c for c in record['candidates'] if c['source_repetition'] == record.get('canonical_repetition')]
    if len(matches) != 1:
        raise ValueError('Replay canonical repetition does not identify one candidate')
    return matches[0]


def validate_inventory(artifacts):
    seen, source_indexes = set(), set()
    for record in artifacts:
        identity = record['instance_id'], record['backend']
        if identity in seen or record['backend'] not in BACKENDS:
            raise ValueError('Duplicate or invalid replay artifact identity')
        seen.add(identity)
        repetitions = set()
        for complete, entries in ((True, record['candidates']), (False, record['incomplete_artifacts'])):
            for entry in entries:
                path = PurePosixPath(entry['path'])
                if path.is_absolute() or '..' in path.parts or not path.parts:
                    raise ValueError('Replay artifact path must stay relative to its source')
                repetition, index = entry['source_repetition'], entry['source_execution_index']
                if (type(repetition) is not int or repetition < 1 or repetition in repetitions or
                        type(index) is not int or index < 1 or index in source_indexes):
                    raise ValueError('Duplicate or invalid source representation identity')
                repetitions.add(repetition)
                source_indexes.add(index)
                if complete:
                    if (type(entry['bytes']) is not int or entry['bytes'] < 0 or
                            not re.fullmatch('[0-9a-f]{64}', entry['sha256'])):
                        raise ValueError('Invalid representation size/hash')
                elif entry['reason'] not in ('generation_incomplete', 'missing_file', 'aspif_incomplete'):
                    raise ValueError('Invalid incomplete-representation reason')
        hashes = {candidate['sha256'] for candidate in record['candidates']}
        expected = 'unavailable' if not hashes else 'ready' if len(hashes) == 1 else 'artifact_hash_disagreement'
        if record['status'] != expected:
            raise ValueError('Replay artifact status contradicts candidate agreement')
        canonical = canonical_candidate(record)
        if canonical is None and 'canonical_repetition' in record:
            raise ValueError('Ineligible representation cannot have a canonical candidate')


def expand_artifacts(artifacts, cases):
    """Derive canonical objects and input descriptors; never persist these copies."""
    validate_inventory(artifacts)
    lookup = {case['id']: case for case in cases}
    if len(lookup) != len(cases):
        raise ValueError('Duplicate replay input descriptor')
    result = []
    for artifact in artifacts:
        identity = artifact['instance_id']
        if identity not in lookup:
            raise ValueError(f'Unknown replay artifact input: {identity}')
        result.append(dict(artifact, instance=lookup[identity], canonical=canonical_candidate(artifact)))
    return result
