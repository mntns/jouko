"""Define workload configurations and generate inputs for the pilot and main suite."""
from itertools import combinations
import hashlib
import json
import math
import random

from . import circuit_workloads as circuit, cycle_workloads as cycle
from . import exclusion_workloads as exclusion, fd_workloads as fd
from . import graph_workloads as graph, inclusion_workloads as inclusion
from . import mixed_cover, sat_workloads as sat, uniprot_small as uniprot
from .cover_sampling import sample_indices, tuple_at

VERSION = 'unified/1'
DESIGN_VERSION = 'adaptive/1'
PILOT_SEEDS = (101, 102, 103)
MAIN_SEED_START = 10001
PILOT_DEFAULTS = dict(growth_factor=2, max_search_sizes=8, relative_tolerance=.2)


def default_design():
    configs = []
    def add(family, model, sizes, **settings):
        suffix = '_'.join(f'{key}{value}' for key, value in settings.items())
        maximum = 32 if family == 'uniprot_fd_cover' else sizes[-1] * 4
        configs.append(dict(id=f'{family}_{model}' + (f'_{suffix}' if suffix else ''),
                            family=family, model=model, min_size=sizes[0],
                            start_size=sizes[1], max_size=maximum, **settings))
    for k in (2,):
        for ratio in (2, 4):
            add(f'cnf_{k}sat', 'random', (3, 6, 10), ratio=ratio)
    for k in (2, 3):
        for model in ('random', 'planted', 'clique_path'):
            add('graph_coloring', model, (4, 8, 16), colors=k)
    for model in ('dag', 'backedge', 'random'):
        add('directed_cycle', model, (4, 16, 64))
    for model in ('random_dag', 'chain', 'shared'):
        add('monotone_circuit', model, (8, 24, 64))
    for model in ('bipartite', 'odd_cycle', 'random'):
        add('exclusion_bipartiteness', model, (4, 16, 64))
    for model in ('random', 'constructed'):
        add('fd_split', model, (3, 4, 6))
        for k in (2, 3):
            add('fd_cover', model, (2, 3, 4), cover_count=k)
    for model in ('random', 'cycle', 'path'):
        add('inclusion_split', model, (4, 12, 32))
    add('uniprot_fd_cover', 'panels', (2, 8, 24))
    for variant in ('none', 'exists', 'forall_exists'):
        add('mixed_cover', variant, (3, 4, 6), branches=2, atoms_per_branch=3)
    return dict(version=DESIGN_VERSION, pilot=dict(PILOT_DEFAULTS), configurations=configs)


def minimum_size(config):
    family = config['family']
    if family == 'graph_coloring':
        return max(4, config['colors'] + 1)
    if family == 'monotone_circuit':
        return 4
    if family in ('cnf_3sat', 'fd_split', 'exclusion_bipartiteness'):
        return 3
    return 2


def validate_source_bounds(design, source):
    """Reject UniProt ranges larger than the available multi-category taxon pool."""
    configs = [c for c in design['configurations'] if c['family'] == 'uniprot_fd_cover']
    if configs:
        fibers = uniprot._read(source)[2]
        available = sum(len(categories) >= 2 for categories in fibers.values())
        for config in configs:
            if config['max_size'] > available:
                raise ValueError(f'{config["id"]}: max_size exceeds the {available} available UniProt taxa')


def validate_design(design):
    if not isinstance(design, dict) or set(design) != {'version', 'pilot', 'configurations'} or design['version'] != DESIGN_VERSION:
        raise ValueError('Expected an adaptive/1 design; write a new design with python3 -m evaluation generate --write-design FILE')
    settings = design['pilot']
    if not isinstance(settings, dict) or set(settings) != set(PILOT_DEFAULTS):
        raise ValueError(f'Pilot settings must contain {sorted(PILOT_DEFAULTS)}')
    for key in ('growth_factor', 'relative_tolerance'):
        value = settings[key]
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError(f'{key} must be a finite number')
    if settings['growth_factor'] <= 1 or not 0 < settings['relative_tolerance'] < 1:
        raise ValueError('growth_factor must exceed 1 and relative_tolerance must be between 0 and 1')
    if type(settings['max_search_sizes']) is not int or settings['max_search_sizes'] < 1:
        raise ValueError('max_search_sizes must be a positive integer')
    configs = design['configurations']
    if not isinstance(configs, list) or not configs:
        raise ValueError('Design needs at least one configuration')
    models = {}
    for config in default_design()['configurations']:
        models.setdefault(config['family'], set()).add(config['model'])
    # Retain support for reading historical 3-SAT designs.
    models['cnf_3sat'] = {'random'}
    seen = set()
    for config in configs:
        if not isinstance(config, dict):
            raise ValueError('Configuration must be an object')
        identity = config.get('id')
        if not isinstance(identity, str) or not identity or any(c not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for c in identity) or identity in seen:
            raise ValueError('Configuration IDs must be unique simple names')
        seen.add(identity)
        family, model = config.get('family'), config.get('model')
        if model not in models.get(family, set()):
            raise ValueError(f'Unsupported family/model: {family}/{model}')
        size_fields = {'min_size', 'start_size', 'max_size'}
        fields = {'id', 'family', 'model'} | size_fields
        fields |= {'ratio'} if family.startswith('cnf_') else {'colors'} if family == 'graph_coloring' else {'cover_count'} if family == 'fd_cover' else {'branches', 'atoms_per_branch'} if family == 'mixed_cover' else set()
        if set(config) != fields:
            raise ValueError(f'Expected configuration fields: {sorted(fields)}')
        for key in fields - {'id', 'family', 'model'} - size_fields:
            if type(config[key]) is not int or config[key] < 1:
                raise ValueError(f'{identity}: {key} must be a positive integer')
        minimum = minimum_size(config)
        if any(type(config[key]) is not int or config[key] < minimum for key in size_fields):
            raise ValueError(f'{identity}: size bounds must be integers at least {minimum}')
        if not config['min_size'] <= config['start_size'] <= config['max_size']:
            raise ValueError(f'{identity}: require min_size <= start_size <= max_size')
        if family == 'graph_coloring' and config['colors'] < 2:
            raise ValueError('Graph coloring requires at least two colors')
        if family == 'mixed_cover' and any(not 2 <= config[k] <= 8 for k in ('branches', 'atoms_per_branch')):
            raise ValueError('Mixed covers need 2..8 branches and atoms per branch')
    return design


def fingerprint(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def make_case(config, size, seed, source=None):
    """One deterministic input; expensive random-source labels remain unknown."""
    family, model = config['family'], config['model']
    rng = random.Random(f'{VERSION}/{config["id"]}/{size}/{seed}')
    positive = seed % 2 == 1
    values = [f'v{i}' for i in range(size)]
    label = 'unknown'
    parameters = dict(size=size, model=model)
    if family.startswith('cnf_'):
        k = int(family[4])
        clauses = [[v if rng.randrange(2) else -v for v in rng.sample(range(1, size + 1), k)]
                   for _ in range(size * config['ratio'])]
        domain = [f'v{i}' for i in range(max(size, len(clauses), k, 2))]
        rows = [[domain[c], domain[p], domain[abs(lit) - 1], domain[int(lit > 0)]]
                for c, clause in enumerate(clauses) for p, lit in enumerate(clause)]
        formula, variables, relations = sat._formula(k), sat.VARIABLES[:], {}
        label = sat._reference(clauses, size) if size <= 8 else 'unknown'
        parameters.update(variables=size, clauses=len(clauses), clause_width=k, ratio=config['ratio'])
    elif family == 'graph_coloring':
        k = config['colors']
        colors = [rng.randrange(k) for _ in values]
        if model == 'clique_path':
            width = k if positive else k + 1
            edges = list(combinations(range(width), 2)) + [(i, i + 1) for i in range(width - 1, size - 1)]
            label = 'sat' if positive else 'unsat'
        else:
            edges = [edge for edge in combinations(range(size), 2)
                     if (model != 'planted' or colors[edge[0]] != colors[edge[1]]) and rng.random() < min(.5, 4 / size)]
            label = 'sat' if model == 'planted' else ('sat' if graph._coloring_backtrack(size, k, edges) is not None else 'unsat') if size <= 8 else 'unknown'
        domain = values + [f'k{i}' for i in range(k)]
        rows = [[values[a], values[b]] for edge in edges for a, b in (edge, edge[::-1])]
        formula, variables = graph._formula(), ['u', 'v']
        relations = {'C': dict(arity=1, tuples=[[f'k{i}'] for i in range(k)])}
        parameters.update(colors=k, vertices=size, edges=len(edges), edge_probability=min(.5, 4 / size))
    elif family in ('directed_cycle', 'exclusion_bipartiteness'):
        order = list(range(size))
        rng.shuffle(order)
        edges = {(order[i], order[i + 1]) for i in range(size - 1)}
        if family == 'directed_cycle':
            if model == 'random':
                edges = {(a, b) for a in range(size) for b in range(size) if a != b and rng.random() < 2 / size}
            else:
                edges |= {(order[a], order[b]) for a in range(size) for b in range(a + 2, size) if rng.random() < 2 / size}
                if model == 'backedge':
                    edges.add((order[-1], order[0]))
            case = cycle.make_case(size, sorted(edges), seed=seed, name=model)
        else:
            edges = {tuple(sorted(edge)) for edge in edges}
            if model == 'random':
                edges = {edge for edge in combinations(range(size), 2) if rng.random() < 3 / size}
            elif model == 'bipartite':
                edges |= {tuple(sorted((order[a], order[b]))) for a in range(size) for b in range(a + 1, size)
                          if a % 2 != b % 2 and rng.random() < 3 / size}
            else:
                edges.add(tuple(sorted((order[0], order[2]))))
            case = exclusion.make_case(size, sorted(edges), seed=seed, name=model)
        return _finish(case, config, size, seed)
    elif family == 'monotone_circuit':
        if model == 'random_dag':
            gates, output = circuit._random_circuit(size, seed)
        else:
            gates, output = circuit._propagation_circuit(size - 3, seed, positive, model == 'shared')
        case = circuit.make_case(gates, output, seed=seed, topology=model)
        return _finish(case, config, size, seed)
    elif family in ('fd_split', 'fd_cover'):
        width = 4 if family == 'fd_split' else 6
        parameters.update(domain_size=size, schema_width=width)
        if family == 'fd_cover':
            parameters['cover_count'] = config['cover_count']
        if model == 'random':
            rows = [tuple_at(i, values, width) for i in sample_indices(rng, size ** width, min(size ** width, 4 * size))]
        elif family == 'fd_split':
            integers = {(0, b, 0, z) for b in range(size) for z in range(2)} | {(0, 0, 0, z) for z in range(size)}
            if not positive:
                integers.add((0, 1, 0, 2))
            rows = [[values[i] for i in row] for row in sorted(integers)]
            label = 'sat' if positive else 'unsat'
        else:
            # Diagonal rows plus a same-determinant fibre of controlled width.
            count = min(size, config['cover_count'] + (not positive))
            integers = {(i,) * 6 for i in range(size)} | {(0, i, 0, i, 0, i) for i in range(count)}
            rows = [[values[i] for i in row] for row in sorted(integers)]
            label = 'sat' if count <= config['cover_count'] else 'unsat'
        domain, relations = values, {}
        formula = fd._split_formula() if width == 4 else fd._cover_formula(config['cover_count'])
        variables = fd.VARIABLES4[:] if width == 4 else fd.VARIABLES6[:]
    elif family == 'inclusion_split':
        if model == 'random':
            indices = sample_indices(rng, size * (size - 1), min(size * (size - 1), 2 * size))
            rows = [[values[i // (size - 1)], values[(i % (size - 1)) + (i % (size - 1) >= i // (size - 1))]] for i in indices]
        else:
            order = values[:]
            rng.shuffle(order)
            rows = [[order[i], order[i + 1]] for i in range(size - 1)]
            if model == 'cycle':
                rows.append([order[-1], order[0]])
            label = 'sat'
        domain, relations, variables, formula = values, {}, ['x', 'y'], inclusion._formula()
    elif family == 'uniprot_fd_cover':
        cases = uniprot.build_cases(source, taxon_counts=(size,), seeds=(seed,), max_domain=10**9)
        case = next(c for c in cases if c['metadata']['expected_result'] == ('sat' if positive else 'unsat'))
        return _finish(case, config, size, seed)
    elif family == 'mixed_cover':
        case = mixed_cover.build_cases(domain=size, width=3, team_size=min(size**3, 4 * size),
            branches=(config['branches'],), atoms=(config['atoms_per_branch'],), variants=(model,),
            formulas=1, data_seeds=1, seed=seed)[0]
        return _finish(case, config, size, seed)
    else:
        raise ValueError(f'Unknown family: {family}')
    case = dict(schema_version='team-mc/1', semantics='lax', expected_result=label,
                structure=dict(domain=domain, relations=relations), team=dict(variables=variables, rows=rows), formula=formula,
                metadata=dict(family=family, parameters=parameters, expected_result=label))
    return _finish(case, config, size, seed)


def _finish(case, config, size, seed):
    identity = f'{config["id"]}__n{size}__s{seed}'
    case.update(id=identity)
    meta = case['metadata']
    meta.update(family=config['family'], seed=seed, configuration_id=config['id'],
                size=size, model=config['model'], structural_group=meta.get('formula_group', identity),
                group_basis='formula_syntax' if meta.get('formula_group') else 'input',
                expected_result=case.get('expected_result', meta['expected_result']))
    meta['parameters'].update(size=size, model=config['model'])
    case['expected_result'] = meta['expected_result']
    return case
