"""Sample cover formulas subject to syntax constraints, without solving them.

The sampler version is part of each random seed, so changing it changes the inputs.
"""
from collections import Counter
import hashlib
import json
import random

VERSION = 'v3-local/1'
PREFIXES = {'none': (), 'exists': (('exists', 'z'),),
            'forall_exists': (('forall', 'u'), ('exists', 'z'))}


def rng(*parts):
    payload = json.dumps([VERSION, *parts], separators=(',', ':'), ensure_ascii=True)
    return random.Random(int.from_bytes(hashlib.sha256(payload.encode()).digest(), 'big'))


def sample_indices(random, population, size):
    # Floyd sampling avoids materializing the Cartesian domain (or len(range)
    # overflow for a large population). Sorting gives stable exported row order.
    chosen = set()
    for upper in range(population - size, population):
        candidate = random.randrange(upper + 1)
        chosen.add(upper if candidate in chosen else candidate)
    return sorted(chosen)


def tuple_at(index, values, width):
    row = []
    for _ in range(width):
        index, digit = divmod(index, len(values))
        row.append(values[digit])
    return list(reversed(row))


def combine(op, nodes):
    if len(nodes) == 1:
        return nodes[0]
    middle = len(nodes) // 2
    return dict(op=op, args=[combine(op, nodes[:middle]), combine(op, nodes[middle:])])


def connected(atoms, variables):
    edges = [set(atom['lhs'] + atom['rhs']) for atom in atoms]
    reached = {variables[0]}
    while True:
        extended = reached | set().union(*(edge for edge in edges if edge & reached))
        if extended == reached:
            return reached == set(variables)
        reached = extended


def sample_cover(random, variant, width, branches, atoms):
    variables = [f'x{i}' for i in range(width)] + [var for _, var in PREFIXES[variant]]
    terms, attempts = [], []
    for _ in range(branches):
        for attempt in range(1, 10001):
            kinds = ['incl', random.choice(('dep', 'excl'))]
            kinds += [random.choice(('dep', 'incl', 'excl')) for _ in range(atoms - 2)]
            random.shuffle(kinds)
            candidate = []
            for op in kinds:
                arity = random.randint(1, min(2, len(variables)))
                lhs = random.sample(variables, arity)
                rhs = random.sample(variables, 1 if op == 'dep' else arity)
                candidate.append(dict(op=op, lhs=lhs, rhs=rhs))
            if connected(candidate, variables):
                terms.append(combine('and', candidate))
                attempts.append(attempt)
                break
        else:
            raise ValueError('Could not sample a connected branch in 10000 attempts')
    formula = combine('or', terms)
    for op, variable in reversed(PREFIXES[variant]):
        formula = dict(op=op, var=variable, body=formula)
    return formula, attempts


def features(formula, width):
    counts = Counter()
    depth = max_width = nesting = alternations = 0

    def visit(node, level, schema_width, prefix):
        nonlocal depth, max_width, nesting, alternations
        op = node['op']
        counts[op] += 1
        depth = max(depth, level)
        max_width = max(max_width, schema_width)
        if op in ('exists', 'forall'):
            prefix = (*prefix, op)
            nesting = max(nesting, len(prefix))
            alternations = max(alternations, sum(a != b for a, b in zip(prefix, prefix[1:])))
            visit(node['body'], level + 1, schema_width + 1, prefix)
        elif op in ('and', 'or'):
            for child in node['args']:
                visit(child, level + 1, schema_width, prefix)

    visit(formula, 0, width, ())
    return dict(depth=depth, max_schema_width=max_width, node_count=sum(counts.values()),
                operator_counts=dict(sorted(counts.items())), quantifier_nesting=nesting,
                quantifier_alternations=alternations, split_count=counts['or'])
