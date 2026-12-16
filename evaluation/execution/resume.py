"""Recover committed results and preserve interrupted attempts before retrying."""
import json


def validate_result(row, planned, index, schema_version=None):
    if type(row.get('execution_index')) is not int or row['execution_index'] != index:
        raise ValueError('Result does not match planned execution index')
    if any(row.get(key) != planned[key] for key in ('instance_id', 'backend', 'repetition')):
        raise ValueError('Result does not match saved execution plan')
    if type(row.get('repetition')) is not int:
        raise ValueError('Invalid result repetition')
    if schema_version is not None and (type(row.get('schema_version')) is not int or row['schema_version'] != schema_version):
        raise ValueError('Result schema does not match this experiment')
    if schema_version == 3 and type(row.get('representation_complete')) is not bool:
        raise ValueError('Pipeline records require explicit representation_complete')


def completed_jobs(out, jobs, *, schema_version=None, repair=True):
    """Validate aggregate rows; read-only checks must not repair interrupted data."""
    path = out / 'results.jsonl'
    rows = []
    partial = False
    if path.exists():
        lines = path.read_text().splitlines()
        for index, line in enumerate(lines):
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                if index != len(lines) - 1:
                    raise ValueError('Invalid non-final result record; cannot resume')
                partial = True
    done = set()
    for row in rows:
        index = row['execution_index']
        if type(index) is not int or index in done or not 1 <= index <= len(jobs):
            raise ValueError('Duplicate or unplanned execution index')
        planned = jobs[index - 1]
        validate_result(row, planned, index, schema_version)
        done.add(index)
    if partial:
        if not repair:
            raise ValueError('Partial final result record; experiment is not durably complete')
        backup = out / 'interrupted_results.jsonl'
        if backup.exists():
            raise ValueError('Existing interrupted_results.jsonl; inspect before resuming')
        path.rename(backup)
        path.write_text(''.join(json.dumps(row) + '\n' for row in rows))
    if repair and path.exists() and rows:
        # A complete JSON object may have been flushed before its newline.
        with path.open('rb+') as stream:
            stream.seek(-1, 2)
            if stream.read(1) != b'\n':
                stream.write(b'\n')
    return done


def prepare_attempt(artifact, out, results, planned, index, *, schema_version=None):
    """Recover a result committed before a crash, or archive an incomplete attempt."""
    saved = artifact / 'result.json'
    if saved.is_file():
        row = json.loads(saved.read_text())
        validate_result(row, planned, index, schema_version)
        if schema_version is not None and row.get('artifact') != str(artifact.relative_to(out)):
            raise ValueError('Committed result artifact does not match the planned directory')
        results.write(json.dumps(row) + '\n')
        return True
    if artifact.exists():
        archive = out / 'interrupted' / artifact.name
        number = 2
        while archive.exists():
            archive = out / 'interrupted' / f'{artifact.name}_{number}'
            number += 1
        archive.parent.mkdir(exist_ok=True)
        artifact.rename(archive)
    return False
