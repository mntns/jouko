"""Solver settings and output formats shared by pipeline and isolated replay."""
import json
import re

KISSAT_OPTIONS = ('-n', '-s', '--no-color')
CLINGO_OPTIONS = ('--models=1', '--parallel-mode=1', '--stats=2')


def kissat_command(executable, path, seed):
    return [executable, *KISSAT_OPTIONS, f'--seed={seed}', str(path)]


def clingo_options(seed):
    return [*CLINGO_OPTIONS, f'--seed={seed}']


def replay_command(backend, executable, path, seed):
    if backend == 'kissat_replay':
        return kissat_command(executable, path, seed)
    if backend == 'clasp_replay':
        return [executable, '--mode=clasp', *clingo_options(seed), '--quiet=2,2,2', '--outf=2', str(path)]
    raise ValueError(f'unknown replay backend: {backend}')


def kissat_decision(line):
    if isinstance(line, bytes):
        line = line.decode('ascii', errors='replace')
    return {'s SATISFIABLE': 'sat', 's UNSATISFIABLE': 'unsat'}.get(line.strip())


def kissat_stats(text):
    diagnostics = {}
    for key in ('decisions', 'conflicts', 'propagations', 'restarts'):
        match = re.search(r'^c\s+' + key + r':?\s+([\d,]+)', text, re.M)
        diagnostics[key] = int(match[1].replace(',', '')) if match else None
    scalars, profiles = {}, {}
    for line in text.splitlines():
        match = re.match(r'^c\s+([\w -]+):\s+([-+\d,.eE]+)\b', line)
        if match:
            value = match[2].replace(',', '')
            scalars[match[1].strip()] = float(value) if any(c in value for c in '.eE') else int(value)
        match = re.match(r'^c\s+([\d.]+)\s+[\d.]+\s+%\s+(\w+)\s*$', line)
        if match:
            profiles[match[2]] = float(match[1])
    if profiles:
        scalars['profile_cpu_seconds'] = profiles
    return diagnostics, scalars


def kissat_output(text, returncode):
    decisions = [decision for line in text.splitlines() if (decision := kissat_decision(line))]
    if len(decisions) != 1:
        raise ValueError('missing or ambiguous Kissat decision')
    outcome = decisions[0]
    if returncode != (10 if outcome == 'sat' else 20):
        raise ValueError(f'invalid exit {returncode} for {outcome}')
    search, stats = kissat_stats(text)
    return outcome, search, stats


def clingo_api_search(stats):
    solver = stats.get('solving', {}).get('solvers', {})
    return {key: solver.get(field) for key, field in
            [('decisions', 'choices'), ('conflicts', 'conflicts'),
             ('propagations', 'propagations'), ('restarts', 'restarts')]}


def clasp_output(text, returncode):
    stats = json.loads(text)
    if not isinstance(stats, dict):
        raise ValueError('expected clasp JSON object')
    outcome = {'SATISFIABLE': 'sat', 'UNSATISFIABLE': 'unsat'}.get(stats.get('Result'))
    if outcome is None:
        raise ValueError('no definitive clasp decision')
    # clingo may set the exhausted-search bit as well as SAT (exit 30).
    if returncode not in ((10, 30) if outcome == 'sat' else (20,)):
        raise ValueError(f'invalid exit {returncode} for {outcome}')
    solver = stats.get('Stats', {}).get('Core', {})
    search = dict(decisions=solver.get('Choices'), conflicts=solver.get('Conflicts'),
                  propagations=None, restarts=solver.get('Restarts'))
    return outcome, search, stats
